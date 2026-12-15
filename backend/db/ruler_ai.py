"""
ruler_ai — the NPC ruler's month (Realm Statecraft wave 3, plan 3.3; Argon
F10-F13). Called by finance_engine._run_month as Step 2b (after the renders,
the modules and the wages, before the commit), and twice more by it: the
solvency clamp at Step 4 (after the steward's skim) and the after-commit
consumers (arms shares, council swaps). Plus `peace_week`, the AI-vs-AI
priced peace the war engine's campaign week asks (behind AI_PRICED_PEACE).

PURE IN MEMORY during the month: it reads ctx (the month's bulk world), two
bulk reads of its own (the nine values, the martial skill) and the people
(manpower state, read once), and writes ONLY into the month's own
structures - ctx gold_delta, the shared county_blobs, finance_state (its own
key, tax_next, the military book's walls). The month's one atomic commit
saves it all. Statements are never run here.

MEMORY: finance_state['ruler_ai'] (this module is its ONE writer) =
    {"last_month": "YYYY-MM",                 monotonic: a replayed month is a no-op
     "rulers":   {top_tid: {"focus", "tax_month": {county_tid: m},
                            "unrest3": {county_tid: [u, u, u]},
                            "works_month", "arms_month", "council_year"}},
     "building": {county_id: {"key", "done_day", "start_day", "title", "top",
                              "paid": {tid: pence},              # cumulative, per payer
                              "months", "inst_d", "inst_n",      # the instalment plan
                              "inst_month", "due", "stalled",    # last month judged, owed, misses
                              "materials", "got", "mat_wait",    # the store's share of the work
                              "site_id", "place_id", "place_name", "slot_index",
                              "where_text", "deepen"}},          # where the work stands (P5d2)
                 (rulers[top] also keeps "goal": the work he is saving toward)
     "needs":    {county_id: {"m": month_index, key: reason-or-""}}}

THE LEVERS (macro-economy M4): each ruler's rulers[top] also keeps net_c (the
last three months' net at the customary bill), intake (24 months, the audit's
year-on-year), dearth (6 months), table_month / focus_month / audit_year.
finance_state gains policy[top]["table"|"focus"] (the household bill and the
steward read them), npc_ai_log (capped decisions), council_review_last,
disgraced_stewards, largesse_op. The Kuzu writes (opinion, audits, acute
steward reviews) ride descriptors to after_commit with the day passed in.

WHO PAYS (stated, F10): NPC accounting is per TITLE (renders land on Count
titles, wages on the ruler's top title). A ruler's chest is the POOL of his
top title and the Count titles he holds; a work is paid by the county's own
title first and the top title tops it up (finance_works._payers' rule). Since
scarcity v2.4 / F07 it is paid by the SAME instalments as the player's (the AI
still never uses works.active - the player's week step would charge it twice):
cost // months at the start (months = ceil(weeks / 4.33)), the same on each
new month the work spans, the remainder when it is done; an instalment the
pool cannot meet pushes the work back a month and counts a miss, STALL_LIMIT
misses in a row abandon it and what was paid is lost. It also draws the SAME
store materials (finance_works.WORK_MATERIALS bought at the county's price
month by month, the missing ones put on the county's extra_want so the land
answers); it is built when the days and the materials are in. On done_day the work is written into
works.built through finance_works.mark_built (the player's completion shape)
with the side effects (built_side_effects). Built works cost upkeep at
the customary rate every month; NPC works never decay.

WHAT HE BUILDS (scarcity v2.4): he ranks the works he could raise by their
monthly return per penny (finance_works.monthly_return_d - the render a work
adds, the dues on its new output at the county's present prices, a granary's
food security where the county is in want) and SAVES toward the best rather
than taking whatever the roll lands on: `rulers[top]["goal"]` and an
"goal" line in npc_ai_log show it. A work nearly as good as the best
(NPC_GOOD_ENOUGH) that he can afford now is built instead of waiting.

HE BORROWS (scarcity v2.7 / F15): a ruler who cannot yet afford the best work on his list,
but whose chest covers its other half, may take a PROJECT LOAN of the half he lacks from a
living merchant (the richest of his realm who can spare it and keep a pound, else the nearest;
none with the coin = no loan, nothing is minted): the principal moves merchant -> his treasury
in the month's own transaction (a statement on ctx["module_stmts"] and the same sum into
gold_delta), the loan lives on his npc_debt record (db/npc_debt.py: 0.5 %/month, 24 months, one
at a time) and is served out of his pool every month (step 2b) to the lender's purse; only a
MISSED instalment becomes distress debt. A sensible ruler borrows when the work's return beats
the rate with margin, his surplus carries 1.5x the instalment, and saving would take months;
a rash one (restraint_lag >= 2) borrows regardless. npc_ai_log: borrow / repaid / loan_missed
/ loan_forgiven. While the loan stands he raises one work at a time.

THE MARKET CHARTER needs the king's licence (state['licence']), which no NPC
path grants: it is never AI-buildable (stated; the real rule, not a guard).
'courting' focus is B1's matchmaking and is not set here.
"""
import datetime
import zlib

from db import econ_catalog as ec
from db import finance_model as fm
from db import finance_military as fmil

STATE_KEY = "ruler_ai"

# --- Budgets --------------------------------------------------------------
RESERVE_BASE_MONTHS = 3          # + rationality/25 + greed/50, clamped 1..8 (tuning 5, was 4)
RESERVE_MIN_MONTHS, RESERVE_MAX_MONTHS = 1, 8

# --- Tax ------------------------------------------------------------------
TAX_HARSH_UNREST_MAX = 30
TAX_HARSH_GREED = 20
TAX_HARSH_COMPASSION_MAX = 40
TAX_LIGHT_UNREST3 = 60
TAX_HOLD_MONTHS = 3              # never changed twice within three months
# Hysteresis (10-24 5-year sim: ~20 counts flipped harsh/light 13-17 times in five
# years, squeeze -> anger -> relent -> squeeze on the three-month clock): a lord
# who had to lighten the render keeps it light until the county is truly calm, and
# does not squeeze that county again for a year.
TAX_LIGHT_UNTIL = 35             # the 3-month mean unrest under which light ends
TAX_RELENT_MONTHS = 12           # no harsh render for this long after going light

# --- Dearth & Wrecks (Commodities W2, C1) ---------------------------------
DEARTH_COMPASSION = 20
DEARTH_GREED = 20
DEARTH_RATIONALITY = 15
WRECK_GREED = 20
WRECK_LOW_COMPASSION = -10

# --- Works ----------------------------------------------------------------
ECON_WORKS = ("mill", "market_charter", "mine_works", "harbour", "granary") + tuple(
    f"ind:{k}" for k in sorted(ec.INDUSTRIES)
)
WAR_WORKS = ("walls", "barracks", "muster_yard", "armoury", "stables")
NEEDS_REFRESH_MONTHS = 12
WORKS_INCLINED_AT = 100.0        # an even temper's weight; under it, never that kind
# The NPC's building, scarcity v2.4 (tune from the balance sim):
NPC_BUILD_COVER = 1.0            # share of a work's FULL cost his spendable chest must cover to start it
                                 # (a prudent lord builds from savings; a project loan for half is how
                                 # he builds sooner - scarcity v2.7)
NPC_STAPLE_BONUS = 2.0           # a work making a staple or comfort his county goes without counts double
                                 # in his payback ranking (tuning 2: the folk's wants drive building)
NPC_GOOD_ENOUGH = 0.7            # a work with this share of the best payback is as good as the best
NPC_SAVE_MAX_MONTHS = 36         # a goal further off than this is dropped for the best he can afford now
NPC_MAT_WAIT_MONTHS = 12         # a work still short of its materials after this long is given up
NPC_PAUSE_DAYS = 30              # a missed instalment pushes the work's done day back this far

# --- Arms -----------------------------------------------------------------
ARMS_MIN, ARMS_MAX = 10, 30      # the arms share target, per cent
ARMS_STEP = 5                    # at most five points a month

# --- The host he raises for a war (war-ambition P2) ------------------------
HOST_WORKS = ("muster_yard", "barracks")   # the war works that give a company slot (the stables only let a horse company be raised)
HOST_RUNWAY_MONTHS = 12          # a new drill level or company is taken on only when his savings, above the plain reserve, carry the whole running cost this long
HOST_COMPANIES_PER_MONTH = 1

# --- Council (item 9, F11/F12) --------------------------------------------
COUNCIL_SWAPS_PER_MONTH = 6      # world-wide (acute steward reviews count too)
COUNCIL_SKILL_GAP = 4            # the holder this far below the best at court
COUNCIL_REVIEW_MAX = 12          # rulers reviewed (pre-selected) a month
COUNCIL_LAY_SEATS = ("chancellor", "marshal", "steward", "spymaster")

# --- The NPC ruler's levers (macro-economy M4; tuned from the balance sim) --
# Table (the household by means). Months are of the CUSTOMARY household bill.
TABLE_HOLD_MONTHS = 3            # never changed twice within three months
TABLE_NET_NEG_MONTHS = 3         # this many months of a customary-table loss -> lean
LORDLY_RICH_MONTHS = 12          # treasury over this many months of household ...
LORDLY_TEMPER_AT = 20            # ... and greed / ambition / boldness at this -> lordly
LORDLY_ANY_MONTHS = 36           # over this many months, lordly for anyone
# Hysteresis (10-24 balance sim: with none, every chest orbited 12-36 months and
# no realm ever fell into debt): once lordly, a greedy/ambitious/bold ruler keeps
# the lordly table until his chest is down to this many months - vanity sinks
# him on the next bad year; a prudent ruler steps back at LORDLY_RICH_MONTHS.
LORDLY_KEEP_MONTHS = 2
STUBBORN_AT = 20                 # greed AND ambition this high: vain, slow to go lean
# Tuning round 2 (10-24 5-year sim: a yes/no "stubborn" - rationality < 0 - caught
# 57 of 109 rulers, yet they stepped back at LORDLY_KEEP_MONTHS like anyone vain,
# and 2 realms in 110 ever owed a penny) became the graded restraint below.
# Graded restraint (user 10-24: stubbornness was a cliff): the months a ruler lets
# a loss or a debt run before he tightens his belt - 0 for the sensible, +1 per 20
# points of irrationality, +2 for the greedy-and-vain, at most RESTRAINT_LAG_MAX.
# The same lag thins the chest a vain ruler keeps before leaving his lordly table.
RESTRAINT_IRRATIONAL_STEP = 20
RESTRAINT_VAIN_LAG = 2
RESTRAINT_LAG_MAX = 5
# Largesse (a rich liege pays his vassals).
LARGESSE_RICH_MONTHS = 24        # treasury over this many months of household
LARGESSE_RATE = 0.01             # of the excess, a month
LARGESSE_MIN = 20                # pence; under this the gift is dust and not paid
LARGESSE_OPINION_CAP = 40        # most OPINION_OF a pair can ever gain from largesse
# Steward focus (accounts | stores only; NPCs have no carts).
FOCUS_HOLD_MONTHS = 6
FOCUS_DEARTH_MONTHS = 2          # dearth/famine in this many of the last six -> stores
FOCUS_WINDOW = 6
# Acute steward review (bypasses the yearly slot and the worst-seat filter).
ACUTE_CORRUPTION = 50            # a held county's chain graft
ACUTE_UNREST3 = 60               # a held county's 3-month mean unrest
ACUTE_GATE_BASE = 0.3            # gate = base + rationality / 200 (keyed)
ACUTE_COOLDOWN_MONTHS = 3        # per ruler, state["council_review_last"]
ACUTE_SKILL_GAP = 2              # replace when the best beats him by this
# The yearly NPC audit.
AUDIT_RATIONALITY = 10           # a rational ruler ...
AUDIT_JUST_HONOUR = 30           # ... or a just one (honour axis; Just = +40)
AUDIT_CORRUPTION = 40            # ... audits when a held county's graft is this high
AUDIT_FALL = 0.20                # ... or his intake fell this share year on year
INTAKE_KEEP = 24                 # months of intake remembered (this year vs last)
AI_LOG_KEEP = 300                # state["npc_ai_log"]
# Sponsored trains (scarcity v2.3): a solvent ruler with a glut in a held county may send one
# train a month on a profitable run (merchant_travel._fill_mandates builds it in the weekly beat).
SPONSOR_P_BASE, SPONSOR_P_SPAN = 0.15, 0.15   # keyed monthly chance: 15 % for an even temper ...
SPONSOR_P_MIN, SPONSOR_P_MAX = 0.03, 0.30     # ... up to 30 % for the greedy and rational, 3 % at least
SPONSOR_MANDATE_DAYS = 27          # the mandate stands this long (about four weekly tries) then lapses

# --- Household knights (Knights II K2) ------------------------------------
LANCE_WAGE = int(fmil.RETINUE_WAGE) + 3 * int(fm.WAGE_BY_ROLE["guard"])
KNIGHTS_MONTHS_COVER = 12          # spare chest months per extra lance
KNIGHTS_GREED_CAP_AT = 50
CAPTIVE_REPLACE_DAYS = 30          # days PRISONER_OF before a fort replaces a captive knight

# --- Retrenchment & recovery (macro-economy M1a / D3 / R6) -----------------
RETRENCH_UNDER_MONTHS = 3          # consecutive months under reserve before retrenchment begins
RETRENCH_RECOVER_MONTHS = 3        # consecutive months >= reserve + 6*household to clear retrenchment
RETRENCH_RECOVER_BILL_MONTHS = 6   # extra household months above reserve needed to recover
RETRENCH_STEPS = ("attendants", "portions", "council")
RETRENCH_COUNCIL_SEATS = ("chancellor", "marshal", "spymaster", "chaplain", "captain")

# --- AI-vs-AI priced peace (built; measured by the decade gate) -----------
import os as _os
AI_PRICED_PEACE = _os.environ.get("SOVEREIGN_AI_PRICED_PEACE", "0") == "1"
# The bisect switch (B3b): finance_engine skips Step 2b whole - the finance
# month exactly as it ran before wave 3. Never set in play.
AI_OFF = _os.environ.get("SOVEREIGN_RULER_AI_OFF", "0") == "1"
AI_PEACE_DEMAND = -40            # the losing AI leader offers at/under this

_TIER_ORDER = {"Count": 1, "Duke": 2, "King": 3, "Emperor": 4}


def h01(key):
    return (zlib.crc32(str(key).encode()) % 100_000) / 100_000.0


def _rows(conn, query, params=None):
    res = conn.execute(query, params or {})
    out = []
    while res.has_next():
        out.append(res.get_next())
    return out


def _one(conn, query, params=None):
    r = _rows(conn, query, params)
    return r[0] if r else None


def _month_index(d):
    return int(d.year) * 12 + int(d.month) - 1


def _clamp(x, lo, hi):
    return max(lo, min(hi, x))


# ---------------------------------------------------------------------------
# Readers (the Rulers window, The Span's chronicle)
# ---------------------------------------------------------------------------

FOCUS_WORDS = {"treasury": "his steward is filling the treasury",
               "building": "his steward is building",
               "arming": "his marshal is arming the people",
               "war": "his realm is at war",
               "courting": "his house is seeking matches"}


def focus_of(conn, tid, state=None):
    """The ruler AI's focus for top title `tid` as of the last account:
    'treasury' | 'building' | 'arming' | 'war' | 'courting' | '' (never
    judged - a player title, or a world before wave 3). The Rulers window
    shows it at KNOWN (FOCUS_WORDS is the fixed narration)."""
    if state is None:
        from db import finance_engine as fe
        state = fe._load_state(conn)
    rec = (((state or {}).get(STATE_KEY) or {}).get("rulers") or {}).get(tid) or {}
    return str(rec.get("focus") or "")


# ---------------------------------------------------------------------------
# The month (Step 2b)
# ---------------------------------------------------------------------------

def _reserve_months(vals):
    m = RESERVE_BASE_MONTHS + vals.get("rationality", 0) / 25.0 \
        + vals.get("greed", 0) / 50.0
    return _clamp(m, RESERVE_MIN_MONTHS, RESERVE_MAX_MONTHS)


def reserve_of(vals, household, net=0, chest=0):
    """Pence a ruler of `vals` keeps back: (4 + rationality/25 + greed/50)
    months (1..8) of his monthly INCOME - the household's cost plus whatever
    the month leaves over it (`net`, his chest's take after the wages) - and
    never less than his realm's war chest (`chest`, war_chest_of): a steward
    does not build his lord out of the coin a war would need.

    Measured on the default world (B3b, 2026-10-14): a count's chest is
    ~16,000d against a household of ~560d and a monthly net of ~+20d (41 of
    97 counts run at a loss), so income alone barely moves the reserve - the
    war chest is what binds, and the monthly start chance (start_chance)
    is what spreads the works over years."""
    income = max(0, int(household)) + max(0, int(net))
    return max(int(round(_reserve_months(vals) * income)), max(0, int(chest)))


def war_chest_of(strength, goal=0):
    """The war engine's own declaration gate for a realm of `strength`
    banners (war_engine: WAR_CHEST_DAYS of a projected host's upkeep), so
    the AI keeps exactly what a war of his would ask of his chest. `goal`:
    the chest his standing war AMBITION asks for (war_engine's chest_goal_d,
    the host the war needs, which is larger than the declaration gate when his
    own banners are short of it) - while one stands he keeps that back, so his
    works wait on the war (war-ambition P1)."""
    from db import war_engine as we
    base = 0
    if strength > 0:
        base = int(strength * we.HOST_COMMIT_FRAC / 100.0
                   * we.WAR_CHEST_UPKEEP * we.WAR_CHEST_DAYS) + 1
    return max(base, max(0, int(goal or 0)))


def chest_goal_of(state, tid):
    """The war-ambition chest goal month() last recorded for top title `tid`
    (rulers[tid]["chest_goal"], 0 when none), for callers that hold the finance
    state but no connection (npc_sinks' reserve)."""
    rec = (((state or {}).get(STATE_KEY) or {}).get("rulers") or {}).get(tid) or {}
    return int(rec.get("chest_goal") or 0)


START_P_BASE, START_P_SPAN = 0.12, 0.13
START_P_MIN, START_P_MAX = 0.05, 0.25


def start_chance(vals):
    """The keyed monthly chance that a ruler starts a work at all (when he
    can afford one): 12 % for an even temper, up to 25 % for the greedy,
    rational and ambitious, down to 5 % for their opposites - so works
    accumulate over years rather than all in the first month."""
    s = (vals.get("greed", 0) + vals.get("rationality", 0)
         + vals.get("ambition", 0)) / 300.0
    return _clamp(START_P_BASE + START_P_SPAN * s, START_P_MIN, START_P_MAX)


def sponsor_chance(vals):
    """The keyed monthly chance that a ruler with a glut sends a sponsored train: greed and
    rationality raise it (he sees the gap and hires a merchant for it), their opposites
    lower it."""
    s = (vals.get("greed", 0) + vals.get("rationality", 0)) / 200.0
    return _clamp(SPONSOR_P_BASE + SPONSOR_P_SPAN * s, SPONSOR_P_MIN, SPONSOR_P_MAX)


def wants_to_build(tid, mkey, vals):
    """This month's keyed roll for top title `tid` (replay-safe)."""
    return h01(f"ruler_ai_start|{tid}|{mkey}") < start_chance(vals)


def realm_strengths(titles, lieges):
    """{title: banners of its de-facto subtree, itself included} - the war
    engine's ctx.strength, from the month's bulk read (finance's
    military_strength is carried on the banditry scale; undone here)."""
    raw = {tid: int(round(int(t.get("military_strength") or 0)
                          / float(fm.GARRISON_BANDITRY_SCALE)))
           for tid, t in titles.items()}
    out = dict(raw)
    for tid in sorted(titles):
        cur, seen = tid, set()
        while cur in lieges and cur not in seen and len(seen) < 6:
            seen.add(cur)
            cur = lieges[cur]
            if cur in out:
                out[cur] += raw[tid]
    return out


def tax_choice(vals, unrest_now, unrest3, gold, reserve, band=None, cur="customary",
               relented=False):
    """The rate a ruler wants for one county (before the hold). Never harsh when
    the county's food band is dearth or famine. Hysteresis: a light render stays
    light until the 3-month mean unrest is under TAX_LIGHT_UNTIL, and a lord who
    `relented` (went light within TAX_RELENT_MONTHS) does not squeeze again."""
    mean3 = sum(unrest3) / float(len(unrest3)) if unrest3 else 0.0
    if unrest3 and mean3 >= TAX_LIGHT_UNREST3:
        return "light"
    if cur == "light" and unrest3 and mean3 >= TAX_LIGHT_UNTIL:
        return "light"
    if band in (ec.BAND_DEARTH, ec.BAND_FAMINE) or relented:
        return "customary"
    if (unrest_now <= TAX_HARSH_UNREST_MAX
            and (vals.get("greed", 0) > TAX_HARSH_GREED or gold < reserve)
            and vals.get("compassion", 0) < TAX_HARSH_COMPASSION_MAX):
        return "harsh"
    return "customary"


def dearth_choice(vals, can_afford=True):
    """The edict motion kind an NPC ruler of `vals` chooses for a county in
    Dearth or Famine (Commodities W2, C1):
      - compassion high -> 'econ_open_barn'
      - greed high      -> None (nothing; the hoard check will find him)
      - rationality     -> 'econ_buy_grain' when the treasury allows
    """
    comp = int((vals or {}).get("compassion", 0) or 0)
    greed = int((vals or {}).get("greed", 0) or 0)
    rat = int((vals or {}).get("rationality", 0) or 0)
    if comp >= DEARTH_COMPASSION and comp > greed:
        return "econ_open_barn"
    if greed >= DEARTH_GREED:
        return None
    if rat >= DEARTH_RATIONALITY and can_afford:
        return "econ_buy_grain"
    return None


def wreck_choice(vals):
    """The wreck motion kind an NPC ruler of `vals` chooses for an open wreck
    on his county's coast (Commodities W2, C1):
      - greed or low compassion -> 'econ_claim_wreck'
      - otherwise               -> 'econ_return_wreck'
    """
    greed = int((vals or {}).get("greed", 0) or 0)
    comp = int((vals or {}).get("compassion", 0) or 0)
    if greed >= WRECK_GREED or comp <= WRECK_LOW_COMPASSION:
        return "econ_claim_wreck"
    return "econ_return_wreck"


def _apply_econ_edict(conn, holder, title_id, motion, econ_st, state,
                      gold_delta, titles, d_ord, res):
    """Run `econ_edicts.apply` in memory for an NPC ruler inside `month()`
    and queue any deed descriptor onto `res['descriptors']` for after-commit."""
    from db import econ_edicts
    from db import finance_engine as fe
    prev_last = econ_st.get("last_day")
    had_last = "last_day" in econ_st
    if int(prev_last or 0) < int(d_ord):
        econ_st["last_day"] = int(d_ord)
    try:
        try:
            out = econ_edicts.apply(
                conn, fe, holder, title_id, motion,
                by="ai", econ_st=econ_st, fin_state=state,
                gold_delta=gold_delta,
            )
        except TypeError:
            out = econ_edicts.apply(
                conn, fe, holder, title_id, motion,
                by="ai", econ_st=econ_st, fin_state=state,
            )
        if (not (out or {}).get("ok")
                and (motion or {}).get("kind") == "econ_buy_grain"
                and isinstance(gold_delta, dict)
                and isinstance(titles, dict)
                and title_id in titles):
            # the edict adds the title's stored gold to gold_delta itself; only an in-memory gold the store
            # does not hold yet (a probe's override) is added, never the stored gold twice (Argon fix1 review)
            _row = None
            try:
                _row = conn.execute("MATCH (t:TitleNode {id: $t}) RETURN coalesce(t.gold, 0)", {"t": title_id})
                _db_gold = int(_row.get_next()[0] or 0) if _row.has_next() else 0
            except Exception:
                _db_gold = 0
            mem_gold = max(0, int(titles[title_id].get("gold") or 0) - _db_gold)
            if mem_gold > 0:
                old_gd = int(gold_delta.get(title_id, 0))
                gold_delta[title_id] = old_gd + mem_gold
                try:
                    out = econ_edicts.apply(
                        conn, fe, holder, title_id, motion,
                        by="ai", econ_st=econ_st, fin_state=state,
                        gold_delta=gold_delta,
                    )
                finally:
                    gold_delta[title_id] = int(gold_delta.get(title_id, 0)) - mem_gold
    finally:
        if had_last:
            econ_st["last_day"] = prev_last
        else:
            econ_st.pop("last_day", None)
    if isinstance(out, dict):
        for desc in out.get("descriptors") or ():
            if isinstance(desc, dict):
                res["descriptors"].append(desc)
        # the grain's carriage reaches the source county's carters and carriers (comb b5, econ_buy_grain)
        for _fc_c, _fc_n in sorted((out.get("folk_credit") or {}).items()):
            _folk_credit(res, _fc_c, _fc_n)
    return out or {"ok": False}


def arms_target(vals, martial):
    """The arms share a ruler wants: 10 % + 20 % x (boldness + ambition)/100
    + (martial - 8)/20, clamped 10..30 (8 = the skill mean, Knights II K10). An
    even or cautious temper keeps the people's default ten in a hundred."""
    s = (vals.get("boldness", 0) + vals.get("ambition", 0)) / 100.0 \
        + (float(martial) - 8.0) / 20.0
    return int(round(_clamp(10.0 + 20.0 * s, ARMS_MIN, ARMS_MAX)))


def works_weights(vals, martial):
    """(economic, war) weights for the month's one start."""
    econ = max(5.0, 100.0 + vals.get("greed", 0) + vals.get("rationality", 0))
    war = max(5.0, 100.0 + vals.get("boldness", 0) + vals.get("ambition", 0)
              + (float(martial) - 8.0) * 5.0)
    return econ, war


def _martials(conn, cids):
    out = {}
    if not cids:
        return out
    try:
        from db.outfit_store import has_column
        if not has_column(conn, "Character", "martial"):
            return out
        unset = []
        for cid, m in _rows(conn, "MATCH (c:Character) WHERE c.id IN $ids "
                                  "RETURN c.id, coalesce(c.martial, -1)",
                            {"ids": sorted(cids)}):
            if m is not None and int(m) >= 0:
                out[cid] = int(m)
            else:
                unset.append(cid)
        if unset:
            # Derived once and written back through the skill's own door
            # (war_engine.martial_of - martial only; skills_of would derive
            # the other four too): reading an unset skill as a flat 10 made
            # the month depend on whether some other step had derived it
            # first (probe_finances' daily == jump caught it).
            from db import war_engine
            for cid in sorted(unset):
                out[cid] = int(war_engine.martial_of(conn, cid))
    except Exception as exc:
        print(f"[ruler_ai] martial read skipped: {exc}")
    return out


def _wars_by_top(conn):
    tops = set()
    try:
        for a, b in _rows(conn, "MATCH (w:WarNode) WHERE w.status IN "
                                "['herald', 'raging'] RETURN w.attacker_title, "
                                "w.defender_title"):
            tops.add(a)
            tops.add(b)
    except Exception:
        pass
    return tops


def _realm_top(lieges, tid):
    cur, seen = tid, set()
    while cur in lieges and cur not in seen and len(seen) < 6:
        seen.add(cur)
        cur = lieges[cur]
    return cur


def _needs(conn, mem, state, county, key, m_idx, lord_cid=None):
    """'' when the work's needs and site are met, else the reason - cached per
    county for the land's fixed needs (a river, a town, a fort, a mine) and
    refreshed yearly. Licence, ind:<kind> needs and site resolution run live."""
    from db import finance_works as fw, work_sites
    spec = fw.WORKS[key]
    if key == "market_charter":
        if not (state.get("licence") or {}).get(county):
            return "needs_licence"
    cache = mem.setdefault("needs", {}).setdefault(county, {})
    if int(cache.get("m", -10 ** 6)) + NEEDS_REFRESH_MONTHS <= m_idx:
        cache.clear()
        cache["m"] = m_idx
    if str(key).startswith("ind:"):
        if key == "ind:mine":
            if "mine_works" not in cache:
                try:
                    cache["mine_works"] = fw.needs_for(conn, state, county, "mine_works", lord_cid) or ""
                except Exception:
                    cache["mine_works"] = "no_mine"
            if cache["mine_works"]:
                return cache["mine_works"]
        try:
            why = fw.needs_for(conn, state, county, key, lord_cid) or ""
        except Exception as exc:
            print(f"[ruler_ai] needs {key} at {county} skipped: {exc}")
            return "error"
    else:
        if key not in cache:
            try:
                cache[key] = spec["needs"](conn, state, county) or ""
            except Exception as exc:
                print(f"[ruler_ai] needs {key} at {county} skipped: {exc}")
                cache[key] = "error"
        why = cache[key]
    if why:
        return why
    try:
        where = work_sites.resolve(conn, state, county, key, lord_cid=lord_cid, slot=False)
    except Exception as exc:
        print(f"[ruler_ai] site {key} at {county} skipped: {exc}")
        return "error"
    if not where["ok"]:
        return where["reason"] or "no_site"
    return ""


WORKS_SOONER = 0.25      # economy round 2 S5: a master steward (20) shortens a work by this share
WASTE_CUT = 0.20         # ...and S3: saves this share of its materials


def _steward_eff(state, tid):
    """The ruler's steward's effective skill (R1): finance_policy.focus_steward_stat over
    state["steward"][top tid]["stw"]; no steward / no snapshot = 0 = no bonus."""
    snap = (((state or {}).get("steward") or {}).get(tid)
            or ((state or {}).get("steward_top") or {}).get(tid) or {})   # E1: a duke/king's top title
    if not snap.get("cid"):
        return 0
    from db import finance_policy as fpol
    # the trade FOCUS binds on the holder's TOP title (as finance_sweep / graft read it), else on tid
    top = ((state or {}).get("steward_policy_tid") or {}).get(tid)
    foc_tid = top if (top and ((state or {}).get("policy") or {}).get(top)) else tid
    return fpol.focus_steward_stat(state, foc_tid, snap.get("stw", 0) or 0)


def _weeks(spec, people, eff=0):
    import math
    # S5: skill shortens the work ONCE, at its start (the record's done_day carries it)
    weeks = max(1, int(round(int(spec["weeks"]) * (1.0 - WORKS_SOONER * float(eff or 0) / 20.0))))
    if people:
        try:
            from db import manpower
            weeks = int(math.ceil(
                weeks * float(manpower.multipliers(people).get("crafts_weeks") or 1.0)))
        except Exception:
            pass
    return max(1, weeks)


def ai_log(state, day, kind, **kw):
    """One decision of the NPC ruler into state["npc_ai_log"] (capped), for the
    balance sim and The Span: a lever that never fires - or fires every month
    for everyone - shows up there."""
    log = state.setdefault("npc_ai_log", [])
    entry = {"day": int(day), "kind": kind}
    entry.update(kw)
    log.append(entry)
    del log[:-AI_LOG_KEEP]


def restraint_lag(vals):
    """Months a ruler of `vals` lets a loss or a debt run before he acts (graded
    restraint): 0 for the sensible, +1 per RESTRAINT_IRRATIONAL_STEP points of
    irrationality, +RESTRAINT_VAIN_LAG for the greedy-and-vain, capped."""
    rat = int(vals.get("rationality", 0) or 0)
    lag = int(round(max(0, -rat) / float(RESTRAINT_IRRATIONAL_STEP)))
    if (int(vals.get("greed", 0) or 0) >= STUBBORN_AT
            and int(vals.get("ambition", 0) or 0) >= STUBBORN_AT):
        lag += RESTRAINT_VAIN_LAG
    return max(0, min(RESTRAINT_LAG_MAX, lag))


def _makes_unmet_want(econ_st, county, key):
    """True when work `key` would make a staple or comfort county `county` is going without
    (econ_step.wants_status), so the folk's wants pull the ruler's building (tuning 2)."""
    try:
        from db import econ_step as _es
        kind = str(key).split(":", 1)[1] if str(key).startswith("ind:") else (
            "mine" if key == "mine_works" else ("mill" if key == "mill" else ""))
        spec = ec.INDUSTRIES.get(kind) or {}
        outs = {g for _i, o in (spec.get("recipes") or ()) for g in o}
        c = ((econ_st or {}).get("counties") or {}).get(county) or {}
        ws = _es.wants_status(c)
        unmet = {it["good"] for it in ws["needs"]["items"] if not it["met"]}
        unmet |= {it["good"] for it in ws["comforts"]["items"] if not it["met"]}
        if kind == "mine":
            return "tools_crate" in unmet       # ore -> iron -> tools: the mine feeds the smith
        return bool(outs & unmet)
    except Exception:
        return False


def table_choice(vals, status, net_neg, gold, cust, cur="customary", debt_months=0):
    """The table (board and lights) a ruler wants for the coming month.
      lean      - he is bankrupt (in receivership the creditors hold the purse
                  and cut the board, whoever he is); or indebted for his
                  restraint_lag months or more (the sensible at once); or his
                  customary table has lost coin long enough (`net_neg`, the
                  caller's TABLE_NET_NEG_MONTHS + lag). Until then an indebted
                  ruler keeps the table he has (a lordly one sinks him further)
      lordly    - his pooled treasury holds more than LORDLY_RICH_MONTHS of the
                  customary household and he is greedy, ambitious or bold, or
                  more than LORDLY_ANY_MONTHS for anyone: the wealth sink. Once
                  lordly he keeps it down to LORDLY_KEEP_MONTHS (vain) or
                  LORDLY_RICH_MONTHS (prudent) of the household, a floor his
                  restraint lag thins (a lag of 2+ spends to the last penny)
      customary - otherwise."""
    lag = restraint_lag(vals)
    if status == "bankrupt":
        return "lean"
    if status != "solvent" or net_neg:
        if status == "solvent" or int(debt_months) >= lag:
            return "lean"
        return "lordly" if cur == "lordly" else "customary"
    if cust > 0:
        temper = max(int(vals.get("greed", 0) or 0), int(vals.get("ambition", 0) or 0),
                     int(vals.get("boldness", 0) or 0)) >= LORDLY_TEMPER_AT
        if cur == "lordly":
            base = LORDLY_KEEP_MONTHS if temper else LORDLY_RICH_MONTHS
            keep = base * max(0.0, 1.0 - lag / 2.0)
            if gold > keep * cust:
                return "lordly"
        if gold > LORDLY_ANY_MONTHS * cust or (temper and gold > LORDLY_RICH_MONTHS * cust):
            return "lordly"
    return "customary"


def largesse_of(gold, cust):
    """Pence a liege with `gold` in his pooled treasury and a customary
    household of `cust` gives his vassals this month: LARGESSE_RATE of what he
    holds over LARGESSE_RICH_MONTHS of household (0 under the dust line)."""
    if cust <= 0:
        return 0
    excess = int(gold) - LARGESSE_RICH_MONTHS * int(cust)
    if excess <= 0:
        return 0
    give = int(excess * LARGESSE_RATE)
    return give if give >= LARGESSE_MIN else 0


def intake_fell(hist):
    """True when the last twelve months of intake fell AUDIT_FALL or more
    against the twelve before (needs the full INTAKE_KEEP months)."""
    h = [int(x) for x in (hist or [])]
    if len(h) < INTAKE_KEEP:
        return False
    prev, cur = sum(h[-INTAKE_KEEP:-12]), sum(h[-12:])
    return prev > 0 and cur <= prev * (1.0 - AUDIT_FALL)


def _pool_pay(titles, gold_delta, payers, amount):
    """Take `amount` pence out of the month's in-memory balances of `payers`, in order. All or
    nothing: {} when the pool is short, else {tid: pence taken}. A title's balance is its standing
    gold plus the month's gold_delta, never driven below nothing."""
    amount = int(amount)
    if amount <= 0:
        return {}
    have = {}
    for p in payers:
        if p in titles and p not in have:
            have[p] = max(0, int(titles[p]["gold"]) + int(gold_delta.get(p, 0)))
    if sum(have.values()) < amount:
        return {}
    taken, left = {}, amount
    for p in payers:
        take = min(left, have.get(p, 0))
        if take > 0:
            gold_delta[p] = int(gold_delta.get(p, 0)) - take
            have[p] -= take
            taken[p] = taken.get(p, 0) + take
            left -= take
        if left <= 0:
            break
    return taken


def _pool_pay_part(titles, gold_delta, payers, amount):
    """As _pool_pay, but takes what the pool holds when it is short (the upkeep of a work is paid as far
    as the purse goes; the rest is simply not done). Returns pence taken; never drives a title below
    nothing."""
    amount = int(amount)
    if amount <= 0:
        return 0
    left = amount
    for p in payers:
        if p not in titles:
            continue
        have = max(0, int(titles[p]["gold"]) + int(gold_delta.get(p, 0)))
        take = min(left, have)
        if take > 0:
            gold_delta[p] = int(gold_delta.get(p, 0)) - take
            left -= take
        if left <= 0:
            break
    return amount - left


def _folk_credit(res, county, pence):
    """The coin an NPC work's debit puts in the works county's common folk (the masons, carpenters,
    carters and quarrymen who did it; was: burned - the player's works already pay them,
    finance_works._folk_ep). The month's pass is inside the finance transaction, so no coin moves
    here: the debit stays a gold_delta and the credit rides `res["folk_credit"]` {county: pence},
    which finance_engine adds to the folk_d of the county after the commit (like the player's
    repairs)."""
    pence = int(pence)
    if pence > 0 and county:
        fc = res.setdefault("folk_credit", {})
        fc[county] = int(fc.get(county, 0)) + pence


def undo_start_folk(res, county, top):
    """A work started this month was undone (solvency): the first instalment goes back to the
    payers, so the folk must not keep it. Called from undo_loans, which solvency runs on every undo."""
    key = f"{county}|{top}"
    amt = int(((res or {}).get("start_folk") or {}).pop(key, 0) or 0)
    if amt > 0:
        fc = res.setdefault("folk_credit", {})
        left = int(fc.get(county, 0)) - amt
        if left > 0:
            fc[county] = left
        else:
            fc.pop(county, None)


def _npc_buy_materials(econ, fw, econ_st, county, rec, titles, gold_delta, payers, res=None):
    """One month's buying for an NPC work: whatever the county store holds of the materials still
    missing, bought at the county's price out of the ruler's pool (the player's week_step rule); the
    still-missing ones go on the county's extra_want so production and trade answer. Returns the
    goods still missing, {} when all are delivered. What is paid reaches the county's folk (the
    carters and quarrymen who sold it) through `res["folk_credit"]` - the buyer is always the
    county's own lord, so there is no other lord's Count title to pay."""
    mats = rec.get("materials") or {}
    got = rec.setdefault("got", {})
    if not mats or not isinstance(econ_st, dict):
        return {}
    c_rec = econ.county(econ_st, county)
    stock = c_rec.get("stock") or {}
    for g in sorted(mats):
        miss = round(max(0.0, float(mats[g]) - float(got.get(g, 0) or 0)), 2)
        if miss <= 0:
            continue
        avail = float(stock.get(g, 0.0) or 0.0)
        if avail <= 0.0:
            continue
        price = max(1, int(econ.price_d(econ_st, county, g)))
        pool = sum(max(0, int(titles[p]["gold"]) + int(gold_delta.get(p, 0)))
                   for p in payers if p in titles)
        buy = round(min(miss, avail, float(pool // price)), 2)
        cost = int(round(buy * price))
        if buy <= 0.0 or cost <= 0 or not _pool_pay(titles, gold_delta, payers, cost):
            continue
        if res is not None:
            _folk_credit(res, county, cost)
        took = econ.take(econ_st, county, g, buy)
        if took > 0.0:
            new = round(float(got.get(g, 0) or 0) + took, 2)
            got[g] = int(new) if new == int(new) else new
    missing = {}
    for g in sorted(mats):
        rem = round(max(0.0, float(mats[g]) - float(got.get(g, 0) or 0)), 2)
        if rem > 0:
            missing[g] = int(rem) if rem == int(rem) else rem
    if missing:
        fw._set_work_extra_want(econ_st, county, rec.get("key"), missing)
    else:
        fw._clear_work_extra_want(econ_st, county, rec.get("key"))
    return missing


def goal_of(state, tid):
    """The work a ruler (top title `tid`) is saving toward, or None: {"county", "key", "cost",
    "since"}. For the Rulers window ("saving for a mine at ...") - read-only."""
    rec = (((state or {}).get(STATE_KEY) or {}).get("rulers") or {}).get(tid) or {}
    g = rec.get("goal")
    return dict(g) if isinstance(g, dict) and g.get("key") else None


def lance_wage():
    """Typical monthly lance wage for an NPC household knight above the static
    quota: `finance_military.RETINUE_WAGE` plus three men-at-arms at
    `finance_model.WAGE_BY_ROLE["guard"]` (75d/mo)."""
    return int(fmil.RETINUE_WAGE) + 3 * int(fm.WAGE_BY_ROLE["guard"])


def knights_target_choice(vals, tier, gold, reserve, cur=None, status="solvent",
                          dearth=False):
    """The household-knight target for an NPC top title of `tier` with pooled
    `gold` and `reserve`: static tier quota `q` plus `extra` from spare coin
    beyond the reserve (12 months of lance wages per extra knight, capped at
    `q` extra, never so many that 12 months of their wages would empty the
    chest), or stepping down by 1 per month toward `q` when `gold < reserve`."""
    q = int(fmil.base_retinue_cap(tier))
    if q <= 0 or AI_OFF:
        return max(0, q)
    prev = max(q, int(cur)) if cur is not None else q
    gold_i = int(gold or 0)
    res_i = int(reserve or 0)
    lw = lance_wage()
    year_w = KNIGHTS_MONTHS_COVER * lw
    max_extra_chest = max(0, (gold_i - 1) // year_w - q)
    if status != "solvent" or gold_i < res_i:
        return max(q, min(prev - 1, q + max_extra_chest))
    vals = vals or {}
    greed = int(vals.get("greed", 0) or 0)
    bold = int(vals.get("boldness", 0) or 0)
    if dearth or (greed >= KNIGHTS_GREED_CAP_AT and bold < 0):
        extra = 0
    else:
        spare = gold_i - res_i
        extra = max(0, int(spare // year_w))
    extra = min(q, extra, max_extra_chest)
    want = q + extra
    if want < prev:
        return max(q, min(prev - 1, q + max_extra_chest))
    return want


def knights_target_of(state, tid, tier="Count"):
    """The household-knight target of an NPC top title `tid`: the static tier
    quota (`finance_military.base_retinue_cap(tier)`) when `AI_OFF` is set or
    the ruler has not yet been judged, else his stored target (never below the
    quota)."""
    base = int(fmil.base_retinue_cap(tier)) if tier else 0
    if AI_OFF or not isinstance(state, dict) or not tid:
        return max(0, base)
    rm = (((state.get(STATE_KEY) or {}).get("rulers") or {}).get(tid)) or {}
    cur = rm.get("knights_target")
    if cur is None:
        return max(0, base)
    return max(0, base, int(cur))


def knight_delta_wage(state, tid, tier="Count"):
    """Monthly wage delta for an NPC top title's household knights above its
    static tier quota: `(knights_target - base_retinue_cap) * lance_wage`
    (never negative; 0 when `AI_OFF`)."""
    q = max(0, int(fmil.base_retinue_cap(tier))) if tier else 0
    target = knights_target_of(state, tid, tier)
    return max(0, int(target) - q) * lance_wage()


def _retrench_top_and_rec(state, tid_or_ruler="", ruler=""):
    """(top_tid, record) of `state["retrenched"]`, found by top title id or by the ruler's cid."""
    ret = state.get("retrenched") if isinstance(state, dict) else None
    if not isinstance(ret, dict) or not ret:
        return "", None
    for cand in (tid_or_ruler, ruler):
        key = str(cand or "")
        if not key:
            continue
        if isinstance(ret.get(key), dict):
            return key, ret[key]
        for t_, rec in sorted(ret.items()):
            if isinstance(rec, dict) and str(rec.get("ruler") or "") == key:
                return str(t_), rec
    return "", None


def retrenched_rec(state, tid_or_ruler="", ruler=""):
    """Return the `state['retrenched'][top_tid]` record for a top title or ruler cid, or None."""
    _tid, rec = _retrench_top_and_rec(state, tid_or_ruler=tid_or_ruler, ruler=ruler)
    return rec


def is_retrenched(state, tid_or_ruler="", ruler=""):
    return retrenched_rec(state, tid_or_ruler=tid_or_ruler, ruler=ruler) is not None


def is_retrenched_under_reserve(state, tid_or_ruler="", ruler=""):
    """True when the ruler is retrenched and his chest is still under his reserve (R6).
    The record's `under` is re-read every month by the monthly pass."""
    rec = retrenched_rec(state, tid_or_ruler=tid_or_ruler, ruler=ruler)
    return isinstance(rec, dict) and bool(rec.get("under", True))


def court_paused(conn, ruler_cid):
    """The one guard the auto-refill paths (ensure_council, ensure_noble_attendants,
    ensure_fort_household_roles, fill_marshals, acute_reviews) ask before they seat anyone:
    is this lord retrenched and still under his reserve (R6)? Reads the finance state through
    finance_engine's door (the live in-memory object during a catch-up)."""
    if conn is None or not ruler_cid:
        return False
    from db import finance_engine as _fe
    return is_retrenched_under_reserve(_fe._load_state(conn), ruler=str(ruler_cid))


def fort_paused(conn, fort_id):
    """court_paused for the lord who keeps `fort_id` (the household paths know a fort, not a lord)."""
    if conn is None or not fort_id:
        return False
    from db import finance_engine as _fe
    from db import household_roles as _hr
    state = _fe._load_state(conn)
    if not state.get("retrenched"):
        return False
    lord = _hr.lord_of_keep(conn, fort_id)
    return bool(lord) and is_retrenched_under_reserve(state, ruler=str(lord))


def retrenched_portions_avail(state, tid_or_ruler, avail, reserve=0):
    """Pro-rata `avail` for `portions.settle` when the ruler has reached retrenchment step 2
    ('portions'): the kin are paid in proportion to how full the chest is against his reserve."""
    avail = max(0, int(avail or 0))
    _top, rec = _retrench_top_and_rec(state, tid_or_ruler=tid_or_ruler)
    if not isinstance(rec, dict) or "portions" not in (rec.get("steps") or ()):
        return avail
    reserve = int(reserve or rec.get("reserve") or 0)
    if reserve > 0 and avail < reserve:
        return max(0, int(avail * avail // reserve))
    return avail


def _ruler_kin_ids(conn, ruler_cid):
    """This lord's kin: himself, spouses, parents, children, siblings (household_roles) and the
    close-kin set (household_generator)."""
    if conn is None or not ruler_cid:
        return {str(ruler_cid)} if ruler_cid else set()
    from db import household_generator as _hg
    from db import household_roles as _hr
    ruler_cid = str(ruler_cid)
    kin = {ruler_cid}
    kin.update(str(x) for x in (_hr._lord_family_ids(conn, ruler_cid) or ()))
    kin.update(str(x) for x in (_hg.close_kin_set(conn, ruler_cid) or ()))
    return kin


def _protected_attendant_charges(conn, ruler_cid, top_tid):
    """The ruler himself, his consort(s) and his heir keep their attendants in step 1."""
    if conn is None or not ruler_cid:
        return {str(ruler_cid)} if ruler_cid else set()
    from db import death_engine as _de
    from db import household_roles as _hr
    ruler_cid = str(ruler_cid)
    protected = {ruler_cid}
    protected.update(str(x) for x in (_hr._spouses_of(conn, ruler_cid) or ()))
    law = _one(conn, "MATCH (t:TitleNode {id: $i}) RETURN coalesce(t.succession_law, '')", {"i": top_tid})
    line = _de.line_of_succession(conn, ruler_cid, law[0] if law else "")
    if line:
        protected.add(str(line[0]))
    return protected


def _ruler_seat_fort(conn, ruler_cid, seat_county=""):
    if conn is None:
        return ""
    from db import household_roles as _hr
    f = _hr.fort_of(conn, ruler_cid)
    if f:
        return str(f)
    if seat_county:
        from db import finance_works as fw    # was never imported here: a NameError on this path
        f = fw._seat_fort_of(conn, seat_county)
        if f:
            return str(f)
    return ""


def _retrench_attendants(conn, state, ruler_cid, top_tid, day_ord):
    """Step 1 of retrenchment: release the attendants of kin other than the ruler, his consort
    and his heir. No replacement is queued (household_roles.release_role, R6). -> [cid]."""
    if conn is None or not ruler_cid:
        return []
    from db import household_generator as _hg
    from db import household_roles as _hr
    from db import seekers as _sk
    _hg._ensure_serves_column(conn)
    charges = _ruler_kin_ids(conn, ruler_cid) - _protected_attendant_charges(conn, ruler_cid, top_tid)
    if not charges:
        return []
    rows = _rows(
        conn,
        "MATCH (a:Character) WHERE a.serves_cid IN $ids AND coalesce(a.is_dead, false) = false "
        "AND NOT 'Player' IN a.roles RETURN a.id ORDER BY a.id",
        {"ids": sorted(charges)},
    )
    # Kin are not hired help (a ruler's own child serving as a page to his brother, or the
    # noble kin of his officers serving as ladies-in-waiting): they keep their places and are
    # never sent off as seekers.
    kin_kept = set(_ruler_kin_ids(conn, ruler_cid))
    try:
        for (o_cid,) in _rows(
                conn, "MATCH (o:Character) WHERE o.council_of = $r AND o.id <> $r "
                      "AND coalesce(o.is_dead, false) = false RETURN o.id", {"r": str(ruler_cid)}):
            ofam = set(str(x) for x in (_hr._lord_family_ids(conn, str(o_cid)) or ()))
            ofam.update(str(x) for x in (_hg.close_kin_set(conn, str(o_cid)) or ()))
            ofam.discard(str(o_cid))
            if ofam:
                for (k_cid,) in _rows(
                        conn, "MATCH (k:Character) WHERE k.id IN $ids "
                              "AND coalesce(k.is_noble, false) = true RETURN k.id",
                        {"ids": sorted(ofam)}):
                    kin_kept.add(str(k_cid))
    except Exception as exc:
        print(f"[retrench] officers' kin unread: {exc}")
    released = []
    for (a_cid,) in rows:
        a_cid = str(a_cid)
        if a_cid == str(ruler_cid) or a_cid in kin_kept:
            continue
        if _hr.release_role(conn, a_cid):
            _sk.leave_service(conn, state, a_cid, ruler_cid, "retrenched", int(day_ord))
            released.append(a_cid)
    return released


def _retrench_council(conn, state, ruler_cid, top_tid, day_ord):
    """Step 3 of retrenchment: leave one council seat empty - the least skilled non-kin
    councillor, NEVER the steward. -> (seat, cid) or ("", "")."""
    if conn is None or not ruler_cid:
        return "", ""
    from db import council_engine as _ce
    from db import officer_missions as _om
    from db import seekers as _sk
    from db import skills as _skills
    sitting = []
    for seat in RETRENCH_COUNCIL_SEATS:
        cid = _om.seat_holder(conn, ruler_cid, seat)
        if cid:
            sitting.append((seat, str(cid)))
    kin = _ruler_kin_ids(conn, ruler_cid)
    cands = [(seat, cid) for seat, cid in sitting if cid not in kin]
    if not cands:
        return "", ""
    csk = _skills.skills_of(conn, [cid for _s, cid in cands])
    seat, cid = min(
        cands,
        key=lambda sc: (int((csk.get(sc[1]) or {}).get(_skills.SEAT_SKILL[sc[0]], 0)), sc[0], sc[1]),
    )
    out = _ce.dismiss_officer(conn, ruler_cid, seat, cid=cid, insult=False, grace=False,
                              day=int(day_ord), state=state)
    if out.get("ok"):
        _sk.leave_service(conn, state, cid, ruler_cid, "retrenched", int(day_ord))
        rec = (state.get("retrenched") or {}).get(top_tid)
        if isinstance(rec, dict):
            cut = rec.setdefault("cut_seats", [])
            if seat not in cut:
                cut.append(seat)     # recovery refills exactly the seats retrenchment cut
        return seat, cid
    return "", ""


def _refill_recovered_court(conn, state, ruler_cid, top_tid, seat_county, day_ord):
    """Recovery: clear the record and the departures, then refill each vacant lay seat from the
    people at his court (appoint_candidates keeps kin-first seating) and let the household
    paths restore attendants. A seat nobody at court can fill is left to ensure_council."""
    from db import council_engine as _ce
    from db import household_generator as _hg
    from db import household_roles as _hr
    from db import officer_missions as _om
    from db import seekers as _sk
    from db import skills as _skills
    cut_seats = [str(x) for x in ((state["retrenched"].get(top_tid) or {}).get("cut_seats") or ())]
    state["retrenched"].pop(top_tid, None)
    if not state["retrenched"]:
        state.pop("retrenched", None)
    _sk.clear_departures(state, lord_cid=ruler_cid, top_tid=top_tid)
    excl = set((state.get("disgraced_stewards") or {}).get(ruler_cid) or ())
    # the lay seats, plus whatever step 3 cut (a chaplain, a captain) - all by the appointment door
    for seat in list(COUNCIL_LAY_SEATS) + [x for x in cut_seats if x not in COUNCIL_LAY_SEATS]:
        if _om.seat_holder(conn, ruler_cid, seat):
            continue
        cands = _ce.appoint_candidates(
            conn, ruler_cid, seat, day=int(day_ord), state=state,
            cap=10 ** 6, exclude=excl if seat == "steward" else (),
        ).get("candidates") or []
        cands = [c for c in cands if not c.get("why_not") and not c.get("swap")]
        if cands:
            csk = _skills.skills_of(conn, [c["cid"] for c in cands])
            best = max(cands, key=lambda c: (
                int((csk.get(c["cid"]) or {}).get(_skills.SEAT_SKILL[seat], 0)), c["cid"]))
            _ce.appoint(conn, ruler_cid, seat, best["cid"], day=int(day_ord), state=state)
    try:
        # a cut seat nobody at court could take (the faith's chaplain) is minted by the ordinary
        # ensure pass, now the court is no longer paused
        _ce.ensure_council(conn, ruler_cid)
    except Exception as exc:
        print(f"[retrench] recovery ensure_council skipped for {ruler_cid}: {exc}")
    fort_id = _ruler_seat_fort(conn, ruler_cid, seat_county=seat_county)
    if fort_id:
        _hr.ensure_fort_household_roles(conn, fort_id, is_doctor=True)
        _hg.ensure_noble_attendants(conn, fort_id)


def retrench_month(state, rm, top_tid, holder, gold, reserve, household, d_ord, seat_county, res):
    """The monthly read (memory only, called from `month` once per NPC ruler): count the months
    under reserve and above reserve + 6 months of the bill, open the retrenched record when the
    chest has stayed under his reserve 3 months or he owes wage arrears, and queue ONE step (or the
    recovery) as a descriptor that `retrench_courts` carries out after the commit."""
    from db import npc_debt
    under = gold < reserve
    rm["under_m"] = int(rm.get("under_m") or 0) + 1 if under else 0
    rich = gold >= reserve + RETRENCH_RECOVER_BILL_MONTHS * int(household)
    rm["rich_m"] = int(rm.get("rich_m") or 0) + 1 if rich else 0
    owes = npc_debt.arrears_owed(state, holder) > 0
    store = state.setdefault("retrenched", {})
    rec = store.get(top_tid)
    desc = {"ruler": holder, "top": top_tid, "county": seat_county}
    if isinstance(rec, dict):
        rec["under"] = bool(under)
        rec["reserve"] = int(reserve)
        if rm["rich_m"] >= RETRENCH_RECOVER_MONTHS:
            res["descriptors"].append(dict(desc, kind="retrench_recover"))
        elif (under or owes) and len(rec.get("steps") or ()) < len(RETRENCH_STEPS):
            res["descriptors"].append(dict(desc, kind="retrench_step"))
    elif rm["under_m"] >= RETRENCH_UNDER_MONTHS or owes:
        store[top_tid] = {"since": int(d_ord), "steps": [], "ruler": holder,
                          "under": bool(under), "reserve": int(reserve)}
        res["descriptors"].append(dict(desc, kind="retrench_step"))
    if not store:
        state.pop("retrenched", None)


# What an NPC lord keeps in his own purse when the realm's need draws on it (the privy purse is
# his own: a pound stays, as finance_loans.MONEYLENDER_KEEP_D leaves a moneylender a pound).
PRIVY_KEEP_D = 240


def privy_draws(conn, descs, day_ord):
    """After the commit, BEFORE court_loans: a lord whose chest is under his reserve first draws on
    his OWN purse (the ruler AI reads chests, never purses) - purse.transfer ("char", holder) ->
    ("title", top), at most what the purse holds above PRIVY_KEEP_D, keyed by the month so a replay
    moves nothing twice. Each queued `court_loan` descriptor is eased by what moved (its need_d falls);
    a need fully met is dropped from the list and its top title returned, so the court loan and that
    month's retrenchment step skip it exactly as a taken loan would. The player is never touched (his
    privy purse is his own order). -> (descs without the met court loans, the met top-title ids)."""
    from db import purse
    met = set()
    moved_by = {}
    out = []
    mkey = datetime.date.fromordinal(int(day_ord)).strftime("%Y-%m")
    # One draw per lord a month: his `privy_topup` (every NPC lord under his reserve, month())
    # tops the chest up toward the reserve; a court loan the same month then asks only the rest.
    tops = {x["top"]: x for x in descs if x.get("kind") == "privy_topup"}
    for x in descs:
        if x.get("kind") == "court_loan" and x["top"] not in tops:
            tops[x["top"]] = x                   # no top-up queued: the loan's need is the draw
    for top, x in sorted(tops.items()):
        try:
            holder = x["ruler"]
            rows = conn.execute("MATCH (c:Character {id: $id}) RETURN coalesce(c.gold, 0), "
                                "'Player' IN c.roles", {"id": holder})
            have, is_player = 0, True
            if rows.has_next():
                r0 = rows.get_next()
                have, is_player = int(r0[0] or 0), bool(r0[1])
            avail = have - PRIVY_KEEP_D
            need = int(x["need_d"])
            if not is_player and avail > 0 and need > 0:
                moved = purse.transfer(conn, ("char", holder), ("title", top), min(need, avail),
                                       "from his own purse", key=f"privy|{top}|{mkey}",
                                       day_ord=int(day_ord))
                moved_by[top] = int(moved or 0)
                if moved >= need:
                    met.add(top)                 # back at his reserve: no loan, no cut this month
        except Exception as exc:
            print(f"[ruler_ai] privy draw {x.get('ruler')} skipped: {exc}")
    for x in descs:
        if x.get("kind") == "privy_topup":
            continue
        if x.get("kind") == "court_loan":
            if x["top"] in met:
                continue
            left = int(x["need_d"]) - moved_by.get(x["top"], 0)
            if left <= 0:
                met.add(x["top"])
                continue
            if left < int(x["need_d"]):
                x = dict(x, need_d=left)
        out.append(x)
    return out, met


def court_loans(conn, state, descs, day_ord):
    """After the commit, BEFORE the retrenchment step (M4 / D1): each needy ruler's queued `court_loan`
    descriptor borrows from his own court - the richest willing courtier of ONE batch read of every
    court (finance_loans.court_lenders), ties by id, never the Steward, never a refusing creditor -
    through finance_loans.take (kind "court", courtesy rate, no usury deed, coin purse to treasury).
    Rulers in id order, so the pass is deterministic. -> the set of top-title ids that borrowed: a lord
    who can borrow from his chancellor has not yet hit bottom, so after_commit holds back that month's
    cut of his court. One ruler's failure is logged and the rest go on."""
    from db import finance_loans
    wanted = sorted((x for x in descs if x.get("kind") == "court_loan"),
                    key=lambda x: (x["ruler"], x["top"]))
    got = set()
    if not wanted:
        return got
    try:
        by_lord = {}
        for m in finance_loans.court_lenders(conn):
            by_lord.setdefault(m["lord"], []).append(m)
    except Exception as exc:
        print(f"[ruler_ai] court lenders skipped: {exc}")
        return got
    no_credit = state.get("no_credit") or {}
    for x in wanted:
        try:
            for m in by_lord.get(x["ruler"], ()):
                if no_credit.get(m["cid"]):
                    continue
                cap = int(m["gold"]) - finance_loans.MONEYLENDER_KEEP_D
                ask = min(int(x["need_d"]), int(x["ceiling_d"]), cap)
                if ask < finance_loans.MIN_CEILING and ask < int(x["need_d"]):
                    continue                        # too little to be worth the ask: the next courtier
                r = finance_loans.take(conn, x["ruler"], x["top"], "court", ask, state=state,
                                       lender=m, ceiling_d=int(x["ceiling_d"]), day_ord=day_ord)
                if r.get("ok"):
                    got.add(x["top"])
                    ai_log(state, day_ord, "court_loan", ruler=x["ruler"], top=x["top"],
                           lender=m["cid"], lender_name=m["name"], principal=int(ask))
                    break
        except Exception as exc:
            print(f"[ruler_ai] court loan {x.get('ruler')} skipped: {exc}")
    return got


def court_repay(conn, state, descs, day_ord, mkey, skip=()):
    """After the commit, after `court_loans` (M4 repayment): the monthly account of every NPC ruler's
    COURT loan, which the player's debt step (finance_loans.month_step / settle) never reaches because
    it runs for player titles only. Interest as the loan's own rate says (the courtesy rate, 0), the
    instalment as finance_loans._plan counts it (the same plan a player's loan keeps), paid
    chest -> courtier's purse through finance_loans.repay (purse.transfer), oldest key first, and never
    more than the chest holds ABOVE the ruler's reserve: a lord under it pays nothing, the loan waits
    (no default, no usury - it is his own court). `sch["month"]` is the replay guard, so a replay or a
    catch-up pays once. A ruler in `skip` borrowed this month (he does not repay the coin he just
    took). The creditor is the loan's current `creditor_cid` (a dead one's claim moves in
    finance_loans.on_creditor_death). One ruler's failure is logged and the rest go on."""
    from db import finance_loans
    from db import purse
    for x in sorted((x for x in descs if x.get("kind") == "court_repay"),
                    key=lambda x: (x["ruler"], x["top"])):
        if x["top"] in skip:
            continue
        try:
            finance_loans._defaults(state)
            live = {r[3] for r in finance_loans._loan_edges(conn, x["ruler"])
                    if str(r[4] or "") == "loan:court"}
            for key in sorted(state["loans"]):
                rec = state["loans"].get(key)
                if not rec or rec.get("kind") != "court" or rec.get("debtor") != x["ruler"] \
                        or key not in live:
                    continue
                sch = state["loan_sched"].setdefault(key, {"n": 0, "amount": 0, "month": ""})
                if sch.get("month") == mkey:
                    continue                        # this account is already struck
                owed = finance_loans._edge_amount(conn, x["ruler"], rec["creditor_cid"], key)
                if owed is None or owed <= 0:
                    continue
                sch["amount"] = int(owed)
                interest, amt, n, due = finance_loans._plan(rec, sch, day_ord)
                if interest:
                    conn.execute("MATCH (a:Character {id: $a})-[r:OWES_DEBT]->(b:Character {id: $b}) "
                                 "WHERE r.case_id = $k SET r.pence = r.pence + $i",
                                 {"a": x["ruler"], "b": rec["creditor_cid"], "k": key, "i": interest})
                sch.update(n=n, amount=amt, month=mkey)
                spare = int(purse.balance(conn, (purse.TITLE, rec["title_id"]))) - int(x["reserve"])
                pay = min(int(due), max(0, spare))
                if pay <= 0:
                    continue                        # under his reserve: the loan waits
                r = finance_loans.repay(conn, x["ruler"], rec["title_id"], key, pay, state=state)
                if r.get("ok"):
                    ai_log(state, day_ord, "court_repay", ruler=x["ruler"], top=x["top"],
                           lender=rec["creditor_cid"], paid=int(r["paid"]), left=int(r["owed_d"]))
        except Exception as exc:
            print(f"[ruler_ai] court repay {x.get('ruler')} skipped: {exc}")


def retrench_courts(conn, state, descs, day_ord):
    """After the commit: carry out each ruler's queued step (one a month, D3 order) or recovery.
    One ruler's failure is logged and the rest go on."""
    for x in sorted(descs, key=lambda x: (x["ruler"], x["top"])):
        rec = (state.get("retrenched") or {}).get(x["top"])
        if not isinstance(rec, dict):
            continue
        try:
            if x["kind"] == "retrench_recover":
                _refill_recovered_court(conn, state, x["ruler"], x["top"], x.get("county", ""), day_ord)
                ai_log(state, day_ord, "retrench_recover", ruler=x["ruler"], top=x["top"])
                continue
            steps = rec.setdefault("steps", [])
            if len(steps) >= len(RETRENCH_STEPS):
                continue
            step = RETRENCH_STEPS[len(steps)]
            if step == "attendants":
                out = _retrench_attendants(conn, state, x["ruler"], x["top"], day_ord)
            elif step == "council":
                out = _retrench_council(conn, state, x["ruler"], x["top"], day_ord)
            else:
                out = []                    # portions: read back by retrenched_portions_avail
            steps.append(step)
            ai_log(state, day_ord, "retrench", ruler=x["ruler"], top=x["top"], step=step, out=out)
        except Exception as exc:
            print(f"[retrench] {x.get('ruler')} {x.get('kind')} skipped: {exc}")


def _is_player_fort(conn, fort_id):
    if conn is None or not fort_id:
        return False
    try:
        from db import knights as _knights
        if _knights.is_player_fort(conn, fort_id):
            return True
    except Exception:
        pass
    try:
        from db import household_roles as _hr
        lord_id = _hr.lord_of_keep(conn, fort_id)
        if lord_id:
            prow = _one(
                conn,
                "MATCH (c:Character {id: $id}) RETURN 'Player' IN c.roles",
                {"id": lord_id},
            )
            if prow and prow[0]:
                return True
    except Exception:
        pass
    return False


def fort_knights_target(conn, fort_id, state=None):
    """The household-knight target for `fort_id` (0 for player forts and
    secondary castellan keeps; `knights_target_of(state, top_tid, top_tier)`
    for an NPC ruler's seat fort)."""
    if conn is None or not fort_id or _is_player_fort(conn, fort_id):
        return 0
    try:
        from db import castellans as _castellans
        reduced = _castellans.reduced_quota(conn, fort_id)
        if reduced is not None:
            return max(0, int(reduced.get("household_knight", 0)))
    except Exception:
        pass
    holder_cid = None
    try:
        from db import household_roles as _hr
        holder_cid = _hr.lord_of_keep(conn, fort_id)
    except Exception:
        holder_cid = None
    top_tid, top_tier = "", ""
    if holder_cid:
        prow = _one(
            conn,
            "MATCH (c:Character {id: $id}) RETURN 'Player' IN c.roles",
            {"id": holder_cid},
        )
        if prow and prow[0]:
            return 0
        held = _rows(
            conn,
            "MATCH (:Character {id: $id})-[:HOLDS_TITLE]->(t:TitleNode) "
            "RETURN t.id, t.tier ORDER BY t.id",
            {"id": holder_cid},
        )
        if held:
            top_tid, top_tier = max(
                held, key=lambda r: (_TIER_ORDER.get(r[1], 0), r[0])
            )
    if not top_tid:
        for q in (
            "MATCH (t:TitleNode)-[:CAPITAL_LOCATION]->(c:LocationNode)"
            "-[:CONTAINS]->(f:LocationNode {id: $fid}) "
            "RETURN t.id, t.tier ORDER BY t.id",
            "MATCH (t:TitleNode)-[:CAPITAL_LOCATION]->(f:LocationNode {id: $fid}) "
            "RETURN t.id, t.tier ORDER BY t.id",
        ):
            trows = _rows(conn, q, {"fid": fort_id})
            if trows:
                top_tid, top_tier = max(
                    trows, key=lambda r: (_TIER_ORDER.get(r[1], 0), r[0])
                )
                break
    if not top_tier:
        try:
            from db.castle_tier import castle_tier
            from db.household_generator import ROLE_CATALOG
            ct = max(1, min(5, int(castle_tier(conn, fort_id))))
            return int(ROLE_CATALOG["household_knight"]["counts"][ct - 1])
        except Exception:
            return 0
    if state is None:
        try:
            from db import finance_engine as _fe
            state = _fe._load_state(conn)
        except Exception:
            state = {}
    return knights_target_of(state, top_tid, top_tier)


def fort_active_knights(conn, fort_id, day_ord=None, exclude_cid=None):
    """Count living `Household Knight`s of `fort_id` who are either non-captive
    or captives held fewer than `CAPTIVE_REPLACE_DAYS` (30) days as of
    `day_ord`."""
    if conn is None or not fort_id:
        return 0
    if day_ord is None:
        drow = _one(conn, "MATCH (g:GameState) RETURN g.current_date")
        day_ord = (
            drow[0].toordinal()
            if drow and drow[0]
            else datetime.date(1066, 1, 1).toordinal()
        )
    elif isinstance(day_ord, datetime.date):
        day_ord = day_ord.toordinal()
    else:
        day_ord = int(day_ord)
    try:
        from db import knights as _knights
        _knights.backfill_fort_knight_homes(conn, fort_id)
        homes = _knights.seat_homes(conn, fort_id)
    except Exception:
        homes = [fort_id]
    if not homes:
        return 0
    cids = [
        r[0]
        for r in _rows(
            conn,
            "MATCH (c:Character) "
            "WHERE c.home_id IN $homes "
            "  AND coalesce(c.is_dead, false) = false "
            "  AND 'Household Knight' IN c.roles "
            "  AND NOT 'Player' IN c.roles "
            "RETURN c.id ORDER BY c.id",
            {"homes": homes},
        )
        if r[0] and r[0] != exclude_cid
    ]
    if not cids:
        return 0
    captive_since = {}
    try:
        for pcid, sday in _rows(
            conn,
            "MATCH (c:Character)-[p:PRISONER_OF]->(t:TitleNode) "
            "WHERE c.id IN $ids "
            "RETURN c.id, coalesce(p.since_day, 0) ORDER BY c.id, t.id",
            {"ids": cids},
        ):
            if pcid not in captive_since:
                captive_since[pcid] = int(sday or 0)
    except Exception:
        pass
    if any(v == 0 for v in captive_since.values()):
        try:
            from db import dungeon as _dungeon
            dp = (_dungeon.load_state(conn) or {}).get("p") or {}
            for pcid, sday in list(captive_since.items()):
                if sday == 0 and isinstance(dp.get(pcid), dict):
                    captive_since[pcid] = int(dp[pcid].get("since") or 0)
        except Exception:
            pass
    active = 0
    for cid in cids:
        if cid not in captive_since:
            active += 1
        elif int(day_ord) - int(captive_since[cid]) < CAPTIVE_REPLACE_DAYS:
            active += 1
    return active


def fort_is_visited_npc(conn, fort_id, blob=None):
    """True when `fort_id` is a visited NPC fort (household knights have been
    materialized there or the household staffing pass has run on it). Unvisited
    NPC forts stay abstract and mint nothing."""
    if conn is None or not fort_id or _is_player_fort(conn, fort_id):
        return False
    if not isinstance(blob, dict):
        try:
            from db.drama_engine import _fort_blob
            blob = _fort_blob(conn, fort_id)
        except Exception:
            blob = {}
    if isinstance(blob, dict) and (
        blob.get("knights_staffed_v1")
        or blob.get("station_rel_v1")
        or blob.get("staff_bonds_v1")
    ):
        return True
    try:
        from db import knights as _knights
        _knights._ensure_home_col(conn)
        homes = _knights.seat_homes(conn, fort_id)
    except Exception:
        homes = [fort_id]
    if homes:
        krow = _one(
            conn,
            "MATCH (c:Character) WHERE c.home_id IN $homes "
            "AND 'Household Knight' IN c.roles "
            "RETURN c.id ORDER BY c.id LIMIT 1",
            {"homes": homes},
        )
        if krow and krow[0]:
            return True
    for q in (
        "MATCH (c:Character)-[:LOCATED_IN]->(f:LocationNode {id: $fid}) "
        "WHERE 'Household Knight' IN c.roles RETURN c.id ORDER BY c.id LIMIT 1",
        "MATCH (f:LocationNode {id: $fid})-[:CONTAINS]->(b:LocationNode)"
        "<-[:LOCATED_IN]-(c:Character) "
        "WHERE b.type = 'Structure' AND 'Household Knight' IN c.roles "
        "RETURN c.id ORDER BY c.id LIMIT 1",
        "MATCH (f:LocationNode {id: $fid})-[:CONTAINS]->(b:LocationNode)"
        "-[:CONTAINS]->(r:LocationNode)<-[:LOCATED_IN]-(c:Character) "
        "WHERE b.type = 'Structure' AND r.type = 'Room' "
        "AND 'Household Knight' IN c.roles RETURN c.id ORDER BY c.id LIMIT 1",
    ):
        row = _one(conn, q, {"fid": fort_id})
        if row and row[0]:
            return True
    return False


def fort_needs_knight_refill(conn, fort_id, day_ord=None, exclude_cid=None):
    """True when `fort_id` is a visited NPC fort whose active household knights
    (plus any already-queued knight hires) are below its `knights_target`."""
    if conn is None or not fort_id or _is_player_fort(conn, fort_id):
        return False
    target = fort_knights_target(conn, fort_id)
    if target <= 0:
        return False
    active = fort_active_knights(conn, fort_id, day_ord=day_ord, exclude_cid=exclude_cid)
    pending_k = 0
    try:
        from db.drama_engine import _fort_blob
        blob = _fort_blob(conn, fort_id)
        pending_k = int((blob.get("pending_hires") or {}).get("household_knight") or 0)
    except Exception:
        pending_k = 0
    return (active + pending_k) < target


# ---------------------------------------------------------------------------
# Project loans: the merchants are the lenders (scarcity v2.7 / F15)
# ---------------------------------------------------------------------------

def _merchant_purses(conn, econ_st):
    """{cid: {"gold", "name", "county"}} for the living merchant souls on the econ roster who hold
    coin: one bulk read, made only in a month when some ruler wants a loan. The county is the one
    their market settlement stands in ('' when unknown)."""
    roster = (econ_st or {}).get("merchants") if isinstance(econ_st, dict) else None
    if not isinstance(roster, dict) or not roster:
        return {}
    where = {}
    for sid in sorted(roster):
        for cid in roster.get(sid) or []:
            where.setdefault(str(cid), str(sid))
    if not where:
        return {}
    try:
        from db import merchant_travel
        _ht = merchant_travel.hop_table(conn)
        sett_county = _ht.get("settlement_county") or {}
        node_county = _ht.get("node_county") or {}
    except Exception as exc:
        print(f"[ruler_ai] merchant roster county map skipped: {exc}")
        sett_county, node_county = {}, {}
    out = {}
    for cid, name, gold, dead in _rows(
            conn, "MATCH (c:Character) WHERE c.id IN $ids "
                  "RETURN c.id, c.name, coalesce(c.gold, 0), coalesce(c.is_dead, false) "
                  "ORDER BY c.id", {"ids": sorted(where)}):
        if dead or int(gold or 0) <= 0:
            continue
        out[cid] = {"gold": int(gold), "name": str(name or ""),
                    "county": str(sett_county.get(where[cid]) or node_county.get(where[cid]) or "")}
    return out


def _pick_lender(conn, purses, principal, realm_counties, work_county, borrower=""):
    """The merchant who lends `principal`: the richest in the borrower's realm (his held counties)
    who can spare it and keep PROJECT_LOAN_LENDER_KEEP_D, else the nearest by road hops to the
    work's county who can. None when no merchant has the coin: no mint, no loan.

    A MONEYLENDER (v2.19 item 7, finance_loans.moneylenders: a rich miser who lends from his own
    purse) is a lender beside the merchants. He is read ONCE for the month (one batched read, kept
    in `purses` itself under the reserved key "__moneylenders__" so a second loan the same month sees
    his purse already reduced by the first: `_borrow` takes the coin off the returned dict's gold),
    and joins `purses` as an ordinary entry marked {"moneylender": True}. A merchant in the realm is
    still the first choice; the miser lends where no merchant can, or where he is the richer at hand.
    A moneylender who sits on the BORROWER's own council is never his lender (his steward is not his
    usurer); the read is shared by the month's borrowers, so each entry carries its "council_of"."""
    from db import npc_debt
    if "__moneylenders__" not in purses:
        try:
            from db import finance_loans
            mls = finance_loans.moneylenders(conn)
        except Exception as exc:
            print(f"[ruler_ai] moneylenders skipped: {exc}")
            mls = []
        purses["__moneylenders__"] = {"gold": 0, "name": "", "county": ""}      # (skipped below: the read marker)
        for m in mls:
            purses.setdefault(m["cid"], {"gold": int(m["gold"]), "name": str(m["name"]),
                                         "county": str(m["county"]), "moneylender": True,
                                         "council_of": str(m.get("council_of") or "")})
    # THE BORROWER'S OWN COURT (M4 / D1): a rich councillor or household earner of any temper lends to his
    # lord at the courtesy rate, no usury (finance_loans.court_lenders, kind "court"); the steward never.
    # Read ONCE for the month, every ruler's court in one batch, kept in `purses` under "__court__"; a
    # court lender joins `purses` marked {"court_of": his lord}, usable by that lord alone (a miser on the
    # borrower's council who the moneylender read skips is HERE his court lender, not his usurer).
    if "__court__" not in purses:
        purses["__court__"] = {"gold": 0, "name": "", "county": ""}
        try:
            from db import finance_loans
            for m in finance_loans.court_lenders(conn):
                cur = purses.get(m["cid"])
                if cur is None:
                    purses[m["cid"]] = {"gold": int(m["gold"]), "name": str(m["name"]),
                                        "county": str(m["county"]), "court_of": str(m["lord"])}
                elif not cur.get("court_of") and cur.get("council_of") == m["lord"]:
                    cur["court_of"] = str(m["lord"])      # a council miser: his lord's court, others' usurer
        except Exception as exc:
            print(f"[ruler_ai] court lenders skipped: {exc}")
    need = int(principal) + int(npc_debt.PROJECT_LOAN_LENDER_KEEP_D)
    purses = {cid: m for cid, m in purses.items() if cid not in ("__moneylenders__", "__court__")}
    able = [(cid, m) for cid, m in sorted(purses.items())
            if int(m["gold"]) >= need
            and not (borrower and m.get("council_of") == borrower and m.get("court_of") != borrower)
            and (not m.get("court_of") or m.get("court_of") == borrower or m.get("moneylender"))]
    if not able:
        return None
    # his own court first: the richest courtier who can spare it, ties by id
    mine = [(cid, m) for cid, m in able if borrower and m.get("court_of") == borrower]
    if mine:
        cid, m = sorted(mine, key=lambda x: (-int(x[1]["gold"]), x[0]))[0]
        return cid, m
    able = [(cid, m) for cid, m in able if not m.get("court_of") or m.get("moneylender")]
    if not able:
        return None
    home = [(cid, m) for cid, m in able if m["county"] and m["county"] in realm_counties]
    if home:
        cid, m = sorted(home, key=lambda x: (-int(x[1]["gold"]), x[0]))[0]
        return cid, m
    hops = {}
    try:
        from db import merchant_travel
        hops = (merchant_travel.hop_table(conn).get("hops") or {}).get(work_county) or {}
    except Exception as exc:
        print(f"[ruler_ai] lender hops skipped: {exc}")
    cid, m = sorted(able, key=lambda x: (int(hops.get(x[1]["county"], 10 ** 6)),
                                         -int(x[1]["gold"]), x[0]))[0]
    return cid, m


def _lenders_alive(conn, cids):
    """{cid: (alive, name)} for the lenders of the loans in service (one read)."""
    cids = sorted({str(c) for c in cids if c})
    out = {c: (False, "") for c in cids}
    if not cids:
        return out
    for cid, name, dead in _rows(
            conn, "MATCH (c:Character) WHERE c.id IN $ids "
                  "RETURN c.id, c.name, coalesce(c.is_dead, false) ORDER BY c.id", {"ids": cids}):
        out[cid] = (not dead, str(name or ""))
    return out


def _credit_stmt(cid, pence):
    """The statement that pays a lender's purse (rides the month's one transaction)."""
    return ("MATCH (c:Character {id: $c}) SET c.gold = coalesce(c.gold, 0) + $p",
            {"c": cid, "p": int(pence)})


def _borrow(conn, state, econ_st, lend, good, spendable, net, surplus_m, rash, realm_counties,
            d_ord, mkey, holder, tid, gold_delta, module_stmts, res):
    """A ruler who cannot yet afford the best works on his list borrows to start one NOW: the
    first of `good` (ranked) for which npc_debt.project_loan_want grants a loan and a merchant
    has the coin. The principal moves merchant -> his treasury (a statement on the month's
    transaction and the same sum into his delta: nothing is minted). A sensible ruler also
    waits instead when saving would take him under PROJECT_LOAN_MIN_WAIT_M months; a rash one
    does not. Returns the candidate to build, or None."""
    from db import npc_debt
    for c in good:
        cost_full = int(c[5] * NPC_BUILD_COVER)
        ret = -float(c[0])
        if not rash and net > 0 and (cost_full - spendable) / float(net) \
                < npc_debt.PROJECT_LOAN_MIN_WAIT_M:
            continue                           # a few months' saving: he waits
        rate_c = npc_debt.PROJECT_LOAN_RATE_M * npc_debt.credit_mult(_steward_eff(state, tid))   # S6
        principal = npc_debt.project_loan_want(cost_full, spendable, surplus_m, ret, rash, rate_m=rate_c)
        if principal <= 0:
            continue
        if lend.get("purses") is None:
            lend["purses"] = _merchant_purses(conn, econ_st)
        got = _pick_lender(conn, lend["purses"], principal, realm_counties, c[3], borrower=holder)
        if got is None:
            continue                           # no merchant has the coin: no loan, no mint
        lender, m = got
        params = {"c": lender, "p": int(principal)}
        module_stmts.append(("MATCH (c:Character {id: $c}) SET c.gold = coalesce(c.gold, 0) - $p",
                             params))
        gold_delta[tid] = int(gold_delta.get(tid, 0)) + int(principal)
        m["gold"] = int(m["gold"]) - int(principal)
        npc_debt.open_project_loan(state, tid, d_ord, principal, lender, m["name"], c[4], c[3],
                                   mkey, rate_m=rate_c)
        res["loans"].append({"top": tid, "county": c[3], "key": c[4], "principal": int(principal),
                             "lender": lender, "params": params})
        ai_log(state, d_ord, "borrow", ruler=holder, top=tid, county=c[3], work=c[4],
               lender=lender, lender_name=m["name"], principal=int(principal),
               service=npc_debt.project_service_d(principal, rate_c), rash=bool(rash),
               ret_m=round(ret, 5))
        return c
    return None


def undo_loans(titles, gold_delta, state, res, county, top):
    """A work started this month was undone (solvency): the loan raised for it goes back too -
    the lender's statement is zeroed in place (the month's batch has not run), the principal
    leaves the ruler's delta, the record and its log line go. -> True when one was undone.
    The start's first instalment, already credited to the county's folk, is taken back here too
    (solvency calls this on every undone start, loan or no loan)."""
    from db import npc_debt
    undo_start_folk(res, county, top)
    for ln in list((res or {}).get("loans") or []):
        if ln.get("county") != county or ln.get("top") != top:
            continue
        gold_delta[top] = int(gold_delta.get(top, 0)) - int(ln["principal"])
        ln["params"]["p"] = 0
        npc_debt.drop_project_loan(state, top)
        log = state.get("npc_ai_log") or []
        for i in range(len(log) - 1, -1, -1):
            if log[i].get("kind") == "borrow" and log[i].get("top") == top \
                    and log[i].get("county") == county:
                del log[i]
                break
        dlog = state.get(npc_debt.LOG_KEY) or []
        for i in range(len(dlog) - 1, -1, -1):
            if dlog[i].get("tid") == top and str(dlog[i].get("why", "")).startswith(
                    "a project loan of"):
                del dlog[i]
                break
        res["loans"].remove(ln)
        return True
    return False


# ---------------------------------------------------------------------------
# The host (war-ambition P2; plans/war-ambition.md Revision 1 items 3, 4, 6)
#
# A ruler preparing a war drills his levy and raises companies, in memory, in
# the month he already holds: no load, no save, no statement. The book is the
# one the war engine's judgement reads (finance_state["military"][top title]:
# drill, companies - _judged_edge's drill_edge / company_edge), marked
# `npc_book` and kept at retinue 0 so the muster's own cap and the hall's
# garrison read it as no sworn retinue. Every cost lands in a real purse:
# the drill in the seat county's folk, a company's wage in its home county's
# folk, the arms bought of the county's store at its price into that county's
# folk. Short arms go on the county's wants (merchants bring them), never an
# outland burn. A ruler with no war, no ambition and no sensed threat whose
# month runs at a loss, or whose chest is under his reserve, stands the host
# down: the arms race ends when the money does.
# ---------------------------------------------------------------------------

def sensed_threat(state, tid, d_ord):
    """HOOK for war-ambition P3: True while the ruler of top title `tid` holds a
    fresh sensed threat (rulers[tid]["threat_until"], a day ordinal P3 writes
    when his intelligence says another realm arms against him). It makes him
    raise a host as an ambition at the stage "host" does. Nothing writes it yet."""
    rec = (((state or {}).get(STATE_KEY) or {}).get("rulers") or {}).get(tid) or {}
    return int(rec.get("threat_until") or 0) > int(d_ord)


def _marshal_free(conn, holder):
    """The ruler's marshal is seated, alive and not a prisoner: no marshal, no
    drill (officer_missions.seat_holder, dungeon.held)."""
    try:
        from db import sites
        p = sites._pass(conn)
        if p is not None:
            mf = p.get("marshal_free")
            if mf is None and p.get("holders"):
                hids = sorted(p["holders"])
                m_of = {}
                for r_cid, cid, roles in _rows(
                        conn, "MATCH (c:Character) WHERE coalesce(c.council_of, '') IN $ids "
                              "AND coalesce(c.is_dead, false) = false "
                              "RETURN c.council_of, c.id, c.roles ORDER BY c.council_of, c.id",
                        {"ids": hids}):
                    if r_cid not in m_of and any(str(x).strip().lower() == "marshal"
                                                 for x in (roles or [])):
                        m_of[r_cid] = cid
                mids = sorted(set(m_of.values()))
                held_m = ({r[0] for r in _rows(
                    conn, "MATCH (c:Character)-[:PRISONER_OF]->(:TitleNode) "
                          "WHERE c.id IN $ids RETURN c.id", {"ids": mids})}
                    if mids else set())
                mf = p["marshal_free"] = {
                    h: (bool(m_of.get(h)) and m_of[h] not in held_m) for h in hids}
            if isinstance(mf, dict) and holder in mf:
                return mf[holder]
    except Exception:
        pass
    try:
        from db import dungeon, officer_missions as om
        cid = om.seat_holder(conn, holder, "marshal")
        return bool(cid) and not dungeon.held(conn, cid)
    except Exception as exc:
        print(f"[ruler_ai] marshal read skipped: {exc}")
        return False


def _home_county(conn, holder):
    """The county a landless ruler lives in (his home place walked up CONTAINS), or ''."""
    try:
        from db import sites
        p = sites._pass(conn)
        if p is not None:
            hc = p.get("home_counties")
            if hc is None and p.get("landless_holders"):
                lids = sorted(p["landless_holders"])
                home_of = {r[0]: (r[1] or "") for r in _rows(
                    conn, "MATCH (c:Character) WHERE c.id IN $ids "
                          "RETURN c.id, coalesce(c.home_id, '') ORDER BY c.id",
                    {"ids": lids})}
                cur = {hid: hid for hid in sorted({v for v in home_of.values() if v})}
                resolved = {}
                for _ in range(8):
                    if not cur:
                        break
                    nodes = sorted(set(cur.values()))
                    types = {r[0]: r[1] for r in _rows(
                        conn, "MATCH (n:LocationNode) WHERE n.id IN $ids RETURN n.id, n.type",
                        {"ids": nodes})}
                    nxt_need = set()
                    for orig, nid in list(cur.items()):
                        tp = types.get(nid)
                        if tp is None:
                            resolved[orig] = ""
                            cur.pop(orig)
                        elif tp == "County":
                            resolved[orig] = nid
                            cur.pop(orig)
                        else:
                            nxt_need.add(nid)
                    if not nxt_need:
                        break
                    parent = {}
                    for nid, pid in _rows(
                            conn, "MATCH (p:LocationNode)-[:CONTAINS]->(n:LocationNode) "
                                  "WHERE n.id IN $ids RETURN n.id, p.id ORDER BY n.id, p.id",
                            {"ids": sorted(nxt_need)}):
                        parent.setdefault(nid, pid)
                    for orig, nid in list(cur.items()):
                        up = parent.get(nid)
                        if up:
                            cur[orig] = up
                        else:
                            resolved[orig] = ""
                            cur.pop(orig)
                hc = p["home_counties"] = {h: resolved.get(home_of.get(h, ""), "") for h in lids}
            if isinstance(hc, dict) and holder in hc:
                return hc[holder]
    except Exception:
        pass
    try:
        from db import war_engine as we
        row = _rows(conn, "MATCH (c:Character {id: $c}) RETURN coalesce(c.home_id, '')",
                    {"c": holder})
        hid = row[0][0] if row and row[0][0] else ""
        return (we._county_of(conn, hid) or "") if hid else ""
    except Exception as exc:
        print(f"[ruler_ai] home county unread: {exc}")
        return ""


def book_of_existing(state, tid):
    """The ruler's NPC military book if one exists (never creates one), else None."""
    m = (state.get("military") or {}).get(tid)
    return m if isinstance(m, dict) else None


def _company_home(conn, county, kind, built):
    """(place id, name) of a place in `county` that may raise a company of
    `kind`: the home must be of the site type of a built, standing work the kind
    needs (finance_military._home_ok's rule), or ('', '')."""
    for key in fmil.COMPANY_KINDS[kind]["needs_work"]:
        b = built.get(key)
        if not (isinstance(b, dict) and int(b.get("condition", 100)) > 0):
            continue
        types = sorted(fmil._WORK_SITE_TYPES.get(key, ()))
        if not types:
            continue
        found = _rows(conn, "MATCH (c:LocationNode {id: $c})-[:CONTAINS]->(l:LocationNode) "
                            "WHERE l.type IN $t RETURN l.id, l.name ORDER BY l.id",
                      {"c": county, "t": types})
        if found:
            return found[0][0], (found[0][1] or found[0][0])
    return "", ""


def _clear_arms_want(econ_st, rm, tid):
    """Take the ruler's call for arms off the county market (he raised the
    company, or the war is off)."""
    cty = rm.pop("arms_want", None)
    if cty and isinstance(econ_st, dict):
        from db import econ
        econ.clear_extra_want(econ_st, cty, f"arms:npc:{tid}")


def _npc_host(conn, h):
    """One ruler's host for the month (see the section header). `h`: titles,
    gold_delta, state, res, econ_st, blobs (the month's county_blobs), tid,
    holder, tier, rm (rulers[tid]), counties [(county title, county loc)],
    pool, amb (the standing ambition, or None), fighting, net, gold, reserve
    (his plain reserve, no ambition goal), d_ord. Returns {"slots_free": free
    company slots over his held counties or None when unread, "marshal": bool
    or None, "spent": pence billed}. Pure memory: the month's one commit saves
    it."""
    from db import econ, finance_works as fw, manpower as _mp, npc_debt
    state, tid, holder, rm = h["state"], h["tid"], h["holder"], h["rm"]
    titles, gold_delta, res = h["titles"], h["gold_delta"], h["res"]
    counties, pool, d_ord = h["counties"], h["pool"], h["d_ord"]
    econ_st, blobs, amb = h["econ_st"], h["blobs"], h["amb"]
    out = {"slots_free": None, "marshal": None, "spent": 0}

    def book_of():
        m = (state.setdefault("military", {})).get(tid)
        if not isinstance(m, dict):
            m = fmil.military_of(state, tid, h["tier"])
            m["retinue"] = 0        # an NPC keeps no sworn retinue (see the section header)
        m["npc_book"] = True
        return m

    book = (state.get("military") or {}).get(tid)
    book = book if isinstance(book, dict) else None
    comps = [c for c in ((book or {}).get("companies") or [])
             if isinstance(c, dict) and c.get("kind") in fmil.COMPANY_KINDS]
    drill = (book or {}).get("drill", "none")
    has_host = drill != "none" or bool(comps)
    stage = (amb or {}).get("stage") or ""
    threat = sensed_threat(state, tid, d_ord)
    preparing = bool(amb) or threat
    raising = stage == "host" or threat

    # Standing tier retinue (Duke/King/Emperor top titles): always billed and auto-scaled
    # even when `not has_host and not raising`, conserving 100% coin via _folk_credit.
    paid_tr = 0
    tr_max = int(_mp.TIER_RETINUE_BANNERS.get(str(h["tier"] or ""), 0))
    if tr_max > 0:
        seat_tr = (counties[0][1] if counties
                   else ((_home_county(conn, holder) or _mp.realm_seat_county(conn, tid) or "")
                         if conn is not None else ""))
        if seat_tr and isinstance(econ_st, dict) and seat_tr not in (econ_st.get("counties") or {}):
            seat_tr = ""
        cur_pct = fmil.tier_retinue_pct_of(state, tid)
        active_b = _mp.tier_retinue_banners(
            conn, tid, h["tier"], fin_state=state, holder_id=holder, is_top=True)
        tr_due = int(active_b) * fmil.TIER_RETINUE_WAGE_PER_BANNER
        tr_short = 0
        if tr_due > 0 and seat_tr:
            if _pool_pay(titles, gold_delta, pool, tr_due):
                paid_tr = tr_due
            else:
                paid_tr = _pool_pay_part(titles, gold_delta, pool, tr_due)
                tr_short = tr_due - paid_tr
            if paid_tr > 0:
                _folk_credit(res, seat_tr, paid_tr)
                out["spent"] += paid_tr
            if h["fighting"] and tr_short > 0 and tid in titles:
                titles[tid]["_wshort"] = int(titles[tid].get("_wshort") or 0) + tr_short
        gold_after = sum(max(0, int(titles[p]["gold"]) + int(gold_delta.get(p, 0)))
                         for p in pool if p in titles)
        net_base, resv = int(h["net"]), int(h["reserve"])
        solvent = (npc_debt.status_of(state, tid) == npc_debt.SOLVENT) and tr_short == 0
        if not seat_tr:
            want_pct = 0
        elif (h["fighting"] or preparing) and solvent and (h["fighting"] or gold_after >= resv):
            want_pct = 100
        else:
            budget = (max(0, net_base) if (solvent and gold_after >= resv)
                      else (max(0, net_base) if (h["fighting"] and tr_short == 0)
                            else max(0, min(net_base, gold_after)) if h["fighting"] else 0))
            want_pct = 0
            for step_p in reversed(fmil.TIER_RETINUE_STEPS):
                if int(round(tr_max * step_p / 100.0)) * fmil.TIER_RETINUE_WAGE_PER_BANNER <= budget:
                    want_pct = step_p
                    break
        if want_pct != cur_pct:
            book = book_of()
            book["tier_retinue_pct"] = want_pct
            book.pop("tier_retinue_pct_next", None)

    if rm.get("arms_want") and not raising:
        _clear_arms_want(econ_st, rm, tid)
    if not has_host and not raising:
        rm.pop("war_signs", None)
        return out
    if not counties:
        # A duke or king often holds no Count title of his own: his folk are those
        # of the county he lives in (war_engine._county_adders' fallback). Without one
        # he has none to pay, so a host he had stands down rather than ride free for
        # good (Argon, war-ambition P2 review 10-26).
        home = _home_county(conn, holder)
        if not home:
            if has_host:
                m = book_of_existing(state, tid)
                if m is not None:
                    m["drill"] = "none"
                    m.pop("drill_next", None)
                    m["companies"] = []
                _clear_arms_want(econ_st, rm, tid)
                rm.pop("war_signs", None)
                ai_log(state, d_ord, "stand_down", ruler=holder, top=tid, drill=drill,
                       companies=len(comps), loss=False, landless=True)
            return out
        counties = [("", home)]
    seat = counties[0][1]
    tag = int((amb or {}).get("since") or 0)
    if rm.get("arms_amb") != tag:            # the crates bought are counted for THIS war
        rm["arms_amb"], rm["arms_bought"] = tag, 0

    pool_gold = lambda: sum(max(0, int(titles[p]["gold"]) + int(gold_delta.get(p, 0)))
                            for p in pool if p in titles)
    due_drill = fmil.DRILL_COST_M.get(drill, 0)
    due_wage = sum(int(fmil.COMPANY_KINDS[c["kind"]]["wage"]) for c in comps)
    due = due_drill + due_wage

    # Stand-down: nothing to prepare for and the money is going.
    if has_host and not preparing and not h["fighting"] \
            and (h["net"] - paid_tr - due < 0 or h["gold"] - paid_tr - due < h["reserve"]):
        m = book_of()
        m["drill"] = "none"
        m.pop("drill_next", None)
        m["companies"] = []
        _clear_arms_want(econ_st, rm, tid)
        rm.pop("war_signs", None)
        rm.pop("arms_bought", None)
        ai_log(state, d_ord, "stand_down", ruler=holder, top=tid, drill=drill,
               companies=len(comps), loss=bool(h["net"] - due < 0))
        return out

    # No marshal, no drill: a seat left empty or a marshal in a cell stops it. Read
    # BEFORE the month's charge - a yard with no marshal was billed for a month it
    # did not drill (Argon, war-ambition P2 review 10-26). Companies need no marshal:
    # their wages are paid and new ones may be raised without him.
    m = book
    if drill != "none":
        out["marshal"] = _marshal_free(conn, holder)
        if not out["marshal"]:
            m["drill"] = drill = "none"
            m.pop("drill_next", None)
            ai_log(state, d_ord, "no_marshal", ruler=holder, top=tid)
        due_drill = fmil.DRILL_COST_M.get(drill, 0)

    # The month's charge for the host in force: drill to the seat county's folk,
    # each company's wage to its home county's folk. A purse that cannot meet it
    # loses the drill (the yard's masters go unpaid) or the company (the swords go home).
    if has_host:
        if due_drill:
            if _pool_pay(titles, gold_delta, pool, due_drill):
                _folk_credit(res, seat, due_drill)
                out["spent"] += due_drill
            else:
                m["drill"] = drill = "none"
                m.pop("drill_next", None)
                ai_log(state, d_ord, "drill_unpaid", ruler=holder, top=tid)
        if comps:
            kept = []
            for c in m.get("companies") or []:
                spec = fmil.COMPANY_KINDS.get(c.get("kind")) if isinstance(c, dict) else None
                if spec is None:
                    kept.append(c)
                elif _pool_pay(titles, gold_delta, pool, int(spec["wage"])):
                    _folk_credit(res, c.get("home_county") or seat, int(spec["wage"]))
                    out["spent"] += int(spec["wage"])
                    kept.append(c)
                else:
                    ai_log(state, d_ord, "company_unpaid", ruler=holder, top=tid,
                           company=c.get("id"))
            m["companies"] = kept
            comps = [c for c in kept if c.get("kind") in fmil.COMPANY_KINDS]

    def monthly():
        return (fmil.DRILL_COST_M.get(drill, 0)
                + sum(int(fmil.COMPANY_KINDS[c["kind"]]["wage"]) for c in comps))

    def can_carry(extra, once=0):
        """His savings above the plain reserve carry the whole running cost, with
        `extra` more a month and `once` paid now, for HOST_RUNWAY_MONTHS."""
        return pool_gold() - int(once) - HOST_RUNWAY_MONTHS * (monthly() + int(extra)) \
            >= int(h["reserve"])

    def slots_free():
        total = 0
        for _t, cty in counties:
            total += int(fw.military_adders(blobs.get(cty))["company_slots"])
        return total - len(comps)

    if raising and not h["fighting"]:
        if out["marshal"] is None:
            out["marshal"] = _marshal_free(conn, holder)
        if out["marshal"]:
            # the drill, one level at a time (the player's path: drill_next, bound
            # after the month's charge by finance_military.promote)
            m = book_of()
            nxt = {"none": "some", "some": "hard"}.get(m.get("drill", "none"))
            if nxt and can_carry(fmil.DRILL_COST_M[nxt] - fmil.DRILL_COST_M.get(drill, 0)):
                m["drill_next"] = nxt
                fmil.promote(state, tid)
                drill = m["drill"]
                ai_log(state, d_ord, "drill", ruler=holder, top=tid, to=drill)
        # a company, when a slot is free and the county's store holds its arms
        made = 0
        if slots_free() > 0:
            cands = []
            for _t, cty in counties:
                built = fw.works_of(blobs.get(cty))["built"]
                for kind in sorted(fmil.COMPANY_KINDS):
                    if any(isinstance(built.get(k), dict)
                           and int(built[k].get("condition", 100)) > 0
                           for k in fmil.COMPANY_KINDS[kind]["needs_work"]):
                        cands.append((cty, kind, built))
            cands.sort(key=lambda x: (h01(f"npc_company|{tid}|{x[0]}|{x[1]}|{d_ord // 28}"),
                                      x[0], x[1]))
            short = None
            crates = int(fmil.COMPANY_ARMS_CRATES)
            for cty, kind, built in cands:
                if made >= HOST_COMPANIES_PER_MONTH:
                    break
                spec = fmil.COMPANY_KINDS[kind]
                c_rec = ((econ_st.get("counties") or {}).get(cty)
                         if isinstance(econ_st, dict) else None)
                cost = 0
                if isinstance(c_rec, dict):
                    price = max(1, int(econ.price_d(econ_st, cty, "arms_crate")))
                    cost = crates * price
                    stock = float((c_rec.get("stock") or {}).get("arms_crate", 0.0) or 0.0)
                    if stock < crates:
                        if short is None and can_carry(int(spec["wage"]), cost):
                            short = cty         # arms to be brought: on the wants list below
                        continue
                if not can_carry(int(spec["wage"]), cost):
                    continue
                loc, name = _company_home(conn, cty, kind, built)
                if not loc:
                    continue
                if cost and not _pool_pay(titles, gold_delta, pool, cost):
                    continue
                if cost:
                    _folk_credit(res, cty, cost)         # the smiths who sold it
                    econ.take(econ_st, cty, "arms_crate", crates)
                    rm["arms_bought"] = int(rm.get("arms_bought") or 0) + crates
                    out["spent"] += cost
                m = book_of()      # a company needs no marshal: the book may be new
                m["company_seq"] = int(m.get("company_seq", 0)) + 1
                if not isinstance(m.get("companies"), list):
                    m["companies"] = []
                m["companies"].append({
                    "id": f"co_{tid}_{m['company_seq']}", "kind": kind,
                    "name": f"the {name} {spec['label']}", "home_loc": loc,
                    "home_county": cty, "size": int(spec["size"]),
                    "size_full": int(spec["size"]), "drill": m.get("drill", "none"),
                    "hired_day": int(d_ord), "npc": True})
                comps = [c for c in m["companies"] if c.get("kind") in fmil.COMPANY_KINDS]
                made += 1
                ai_log(state, d_ord, "company", ruler=holder, top=tid, company=kind,
                       county=cty, arms_d=cost)
            if made:
                _clear_arms_want(econ_st, rm, tid)
            elif short is not None and isinstance(econ_st, dict):
                # the smiths have none to sell: his want for arms reaches the market,
                # where the merchants answer it (the way a work's missing materials do)
                if rm.get("arms_want") not in (None, short):
                    _clear_arms_want(econ_st, rm, tid)
                if rm.get("arms_want") != short:
                    econ.set_extra_want(econ_st, short, f"arms:npc:{tid}",
                                        {"arms_crate": crates})
                    rm["arms_want"] = short
                    ai_log(state, d_ord, "arms_wanted", ruler=holder, top=tid, county=short)
    out["slots_free"] = slots_free()

    # What the host looks like from outside (war_engine._ambition_signs folds it
    # into the ambition record; P3 senses it).
    cur = ((state.get("military") or {}).get(tid) or {})
    ncomp = len([c for c in (cur.get("companies") or [])
                 if isinstance(c, dict) and c.get("kind") in fmil.COMPANY_KINDS])
    rm["war_signs"] = {"drill": cur.get("drill", "none"), "companies": ncomp,
                       "arms_bought": int(rm.get("arms_bought") or 0)}
    return out


# P7b: chance finds (D10) and NPC prospecting (R4, R5), in memory from ONE catalogue read a pass.
CHANCE_FIND_P = 0.02             # a county with an unfound hidden site: this chance a month its holder learns one
CHANCE_FIND_KIN = 1.75           # ...and this much more where folk already work ground at the same point
CHANCE_FIND_FOLK_AT = 400        # folk at which the chance is the base; fewer hands, fewer eyes
PROSPECT_P = 0.08                # an NPC lord's keyed monthly chance to send prospectors (only when no work started)


def _hidden_catalog(conn):
    """{county_id: [{id, kind, ore, point_id}]} of every hidden, unfound site, from two reads for the whole
    world (once per monthly pass: never a query per county or per site)."""
    from db import sites
    p = sites._pass(conn)
    if p is not None and "hid_catalog" in p:
        return p["hid_catalog"]
    out = {}
    if p is not None and p.get("_world_loaded"):
        try:
            for cid, srows in sorted((p.get("struct_rows") or {}).items()):
                c_structs = []
                for pid, ptype, sid, sname, raw in srows:
                    if ptype in sites._NON_WILD_PARENTS or not raw or "hidden_at_forge" not in raw:
                        continue
                    blob = sites._parse_blob(raw)
                    if not blob.get("hidden_at_forge") or blob.get(sites.FOUND_KEY) \
                            or blob.get("worked_at_birth"):
                        continue
                    kind = sites._resolve_landmark_kind(sname, blob)
                    if kind:
                        c_structs.append({"id": sid, "kind": kind, "ore": "", "point_id": pid or ""})
                if c_structs:
                    c_structs.sort(key=lambda x: str(x["id"] or ""))
                    out.setdefault(cid, []).extend(c_structs)
            for cid, mrows in sorted((p.get("county_mines") or {}).items()):
                for mid, mname, raw in mrows:
                    if not raw or "hidden_at_forge" not in raw:
                        continue
                    blob = sites._parse_blob(raw)
                    if blob.get("hidden_at_forge") and not blob.get(sites.FOUND_KEY) \
                            and not blob.get("worked_at_birth"):
                        out.setdefault(cid, []).append(
                            {"id": mid, "kind": "Mine",
                             "ore": sites._resolve_mine_ore(mname, blob), "point_id": ""})
        except Exception as exc:
            print(f"[ruler_ai] hidden catalogue unread: {exc}")
            out = {}
        p["hid_catalog"] = out
        return out
    try:
        res = conn.execute(
            "MATCH (c:LocationNode {type: 'County'})-[:CONTAINS]->(p:LocationNode)"
            "-[:CONTAINS]->(s:LocationNode {type: 'Structure'}) WHERE s.blob CONTAINS 'hidden_at_forge' "
            "RETURN c.id, p.id, p.type, s.id, s.name, s.blob ORDER BY c.id, s.id")
        while res.has_next():
            cid, pid, ptype, sid, sname, raw = res.get_next()
            blob = sites._parse_blob(raw)
            if ptype in sites._NON_WILD_PARENTS or not blob.get("hidden_at_forge") \
                    or blob.get(sites.FOUND_KEY) or blob.get("worked_at_birth"):
                continue
            kind = sites._resolve_landmark_kind(sname, blob)
            if kind:
                out.setdefault(cid, []).append({"id": sid, "kind": kind, "ore": "", "point_id": pid or ""})
        res = conn.execute(
            "MATCH (c:LocationNode {type: 'County'})-[:CONTAINS]->(m:LocationNode {type: 'Mine'}) "
            "WHERE m.blob CONTAINS 'hidden_at_forge' RETURN c.id, m.id, m.name, m.blob ORDER BY c.id, m.id")
        while res.has_next():
            cid, mid, mname, raw = res.get_next()
            blob = sites._parse_blob(raw)
            if blob.get("hidden_at_forge") and not blob.get(sites.FOUND_KEY) and not blob.get("worked_at_birth"):
                out.setdefault(cid, []).append(
                    {"id": mid, "kind": "Mine", "ore": sites._resolve_mine_ore(mname, blob), "point_id": ""})
    except Exception as exc:
        print(f"[ruler_ai] hidden catalogue unread: {exc}")
        out = {}
    if p is not None:
        p["hid_catalog"] = out
    return out


def _unfound(conn, state, county, holder):
    """The county's hidden sites `holder` has not found and nobody works: what a find can teach him."""
    from db import sites
    known = sites.known_ids(state, holder)
    worked = sites.worked_ids(conn, state)
    return [s for s in _hidden_catalog(conn).get(county, ()) if s["id"] not in known and s["id"] not in worked]


def _worked_points(conn, county, worked):
    """The wilderness points of `county` where folk already work a site: a site worked since birth or in
    `worked` (never a string guess over ids: a forged world's site and point ids are independent uuids).
    ONE read of every landmark under a point for the whole world, kept in the pass."""
    from db import sites
    p = sites._pass(conn)
    if p is not None and p.get("_world_loaded"):
        pts = p.setdefault("pt_sites", {})
        if county not in pts:
            c_pts = []
            for pid, ptype, sid, sname, raw in (p.get("struct_rows") or {}).get(county, ()):
                if ptype in sites._NON_WILD_PARENTS or not pid:
                    continue
                blob = sites._parse_blob(raw)
                if sites._resolve_landmark_kind(sname, blob):
                    born = bool(blob.get("worked_at_birth", not blob.get("hidden_at_forge", False)))
                    c_pts.append((pid, sid, born))
            pts[county] = c_pts
        return {pid for pid, sid, born in pts[county] if born or sid in worked}
    rows = p.get("pt_sites") if p is not None else None
    if rows is None:
        rows = {}
        try:
            res = conn.execute(
                "MATCH (c:LocationNode {type: 'County'})-[:CONTAINS]->(p:LocationNode)"
                "-[:CONTAINS]->(s:LocationNode {type: 'Structure'}) "
                "RETURN c.id, p.id, p.type, s.id, s.name, s.blob ORDER BY c.id, s.id")
            while res.has_next():
                cid, pid, ptype, sid, sname, raw = res.get_next()
                if ptype in sites._NON_WILD_PARENTS or not pid:
                    continue
                blob = sites._parse_blob(raw)
                if sites._resolve_landmark_kind(sname, blob):
                    born = bool(blob.get("worked_at_birth", not blob.get("hidden_at_forge", False)))
                    rows.setdefault(cid, []).append((pid, sid, born))
        except Exception as exc:
            print(f"[ruler_ai] point sites unread: {exc}")
        if p is not None:
            p["pt_sites"] = rows
    return {pid for pid, sid, born in rows.get(county, ()) if born or sid in worked}


def _chance_finds(conn, state, county_owner, people_of, county_blobs, d_ord, mkey, only_player=False):
    """D10/M2/M3: each month a county with an unfound hidden site rolls (its own seeded key) a small chance
    that its holder learns one (how="chance"), likelier where folk work the land at that point and where
    there are hands to see. A player hears it as a line in the steward's account (no toast); an NPC lord
    just learns it - known_sites is per lord, so it never reaches the player's view."""
    from db import finance_works as fw, finance_sweep as fsw, sites, prospect
    for county in sorted(county_owner):
        _ctid, holder, is_pl = county_owner[county]
        if not holder or (only_player and not is_pl) or county not in _hidden_catalog(conn):
            continue
        cands = _unfound(conn, state, county, holder)
        if not cands:
            continue
        wpts = _worked_points(conn, county, sites.worked_ids(conn, state))
        kin = any(s["point_id"] and s["point_id"] in wpts for s in cands)
        folk = int(((people_of.get(county) or {}).get("total") or CHANCE_FIND_FOLK_AT) or CHANCE_FIND_FOLK_AT)
        p = CHANCE_FIND_P * (CHANCE_FIND_KIN if kin else 1.0) \
            * (0.5 + 0.5 * min(2.0, folk / float(CHANCE_FIND_FOLK_AT)))
        if h01(f"chance_find|{county}|{mkey}") >= p:
            continue
        picked = cands[min(len(cands) - 1, int(h01(f"chance_find_pick|{county}|{mkey}") * len(cands)))]
        if sites.learn(state, holder, picked["id"], how="chance", day=d_ord) and is_pl:
            cname = fw._county_name(conn, county) or county
            line = prospect._found_tiding(conn, cname, picked).replace(
                f"The men sent to prospect {cname} bring word that", f"Folk of {cname} let it be known that")
            fsw.push_tiding(state, line)


def player_chance_finds(conn, ctx):
    """The player's chance finds alone, for a month when the ruler AI is switched off (the NPC lords' part is
    the AI's): the same roll and keys as in `month`, one sites pass read once. Best-effort, in memory."""
    from db import sites, manpower
    state, d = ctx["state"], ctx["day"]
    county_owner = {}
    for tid, drow in (ctx.get("demesne") or {}).items():
        t = (ctx.get("titles") or {}).get(tid)
        if t and t.get("is_player") and t.get("holder") and drow.get("county"):
            county_owner[drow["county"]] = (tid, t.get("holder"), True)
    if not county_owner:
        return
    sites.begin_pass(conn, state)
    try:
        people_of = (manpower.load_state(conn) or {}).get("counties") or {}
        _chance_finds(conn, state, county_owner, people_of, ctx["county_blobs"], d.toordinal(),
                      f"{d.year:04d}-{d.month:02d}", only_player=True)
    finally:
        sites.end_pass(conn)


def _settle_prospects(conn, state, county_owner, player_holders, d_ord):
    """R4/R5: an NPC lord's prospectors come back after their weeks, settled by prospect.step's own roll
    (his steward's skill; the same keys and pick). A county no longer held by the lord who sent them drops
    the record (conquest). A player's record is prospect.step's, never touched here."""
    from db import prospect, sites
    pros = state.get(prospect.PROSPECTS_KEY)
    if not isinstance(pros, dict):
        return
    for county in sorted(pros):
        rec = pros.get(county)
        lord = str(rec.get("lord_cid") or "") if isinstance(rec, dict) else ""
        if lord in player_holders:
            continue
        owner = county_owner.get(county)
        if not lord or not owner or str(owner[1] or "") != lord or owner[2]:
            pros.pop(county, None)
            continue
        due = int(rec.get("due_day") or 0)
        if d_ord < due:
            continue
        pros.pop(county, None)
        tid = str(rec.get("title_id") or owner[0])
        cands = _unfound(conn, state, county, lord)
        chance = min(0.90, 0.35 + 0.025 * float(_steward_eff(state, tid) or 0))
        if cands and prospect.h01(f"prospect|{tid}|{county}|{due}") < chance:
            idx = min(len(cands) - 1, int(prospect.h01(f"prospect_pick|{tid}|{county}|{due}") * len(cands)))
            sites.learn(state, lord, cands[idx]["id"], how="prospect", day=d_ord)


def month(conn, ctx):
    """Step 2b. ctx: titles, lieges, demesne, gold_delta, county_blobs,
    module_stmts, state, day (the account date), today_ord. Returns the
    month's result {"descriptors", "blobs", "starts"} for finance_engine:
    `blobs` - the county ids whose blob this module changed (finance_engine
    queues their write after every other module's, so the last write carries
    everything); `starts` - this month's starts, for the solvency clamp to
    undo first; `descriptors` - the after-commit work (arms, council); `folk_credit` -
    {county: pence} the works' instalments, materials and upkeep put in that county's folk
    (finance_engine adds it to folk_d after the commit; an undone start takes its share back)."""
    from db import econ, finance_works as fw
    from db import finance_policy as fpol
    from db import graft, npc_debt
    titles = ctx["titles"]
    lieges = ctx.get("lieges") or {}
    demesne = ctx.get("demesne") or {}
    gold_delta = ctx["gold_delta"]
    county_blobs = ctx["county_blobs"]
    state = ctx["state"]
    d = ctx["day"]
    d_ord = d.toordinal()
    m_idx = _month_index(d)
    mkey = f"{d.year:04d}-{d.month:02d}"
    res = {"descriptors": [], "blobs": set(), "starts": [], "loans": [],
           "folk_credit": {}, "start_folk": {}}

    mem = state.setdefault(STATE_KEY, {})
    if (mem.get("last_month") or "") >= mkey:
        return res          # this month was already judged (a replay)
    mem["last_month"] = mkey
    # A subsidy being collected (M5, db/subsidy.py) strikes its month after the commit, so the pass must
    # reach after_commit even in a month with nothing else to do.
    from db import subsidy as _subsidy
    if _subsidy.active(state):
        res["descriptors"].append({"kind": "subsidy_collect"})
    # The weak seek a protector (world-titles R2, db/protection.py): its Kuzu writes run after the commit.
    res["descriptors"].append({"kind": "protection_pass"})
    sub_wars = None                # the active wars, read once and only if a king is in the list
    rulers_mem = mem.setdefault("rulers", {})
    building = mem.setdefault("building", {})

    ctx_econ = ctx.get("econ") if isinstance(ctx.get("econ"), dict) else None
    econ_st = ctx_econ
    if not isinstance(econ_st, dict):
        econ_st = fw._get_econ_for_needs(conn, state)
    cdict = getattr(conn, "__dict__", None)
    had_live = isinstance(cdict, dict) and "_sov_econ_live" in cdict
    prev_live = cdict.get("_sov_econ_live") if had_live else None
    if isinstance(cdict, dict) and isinstance(econ_st, dict):
        cdict["_sov_econ_live"] = econ_st
    from db import sites as _sites_pass
    _sites_pass.begin_pass(conn, state)     # H7: worked ids, hidden candidates, county sites read once
    _sites_pass.preload_world_pass(conn)    # batch all counties + 1-hop/2-hop children (3 reads vs ~15-25/county)

    try:
        # The NPC rulers: every holder of a non-player title, his top title the
        # wages' own (highest tier, then the greatest id).
        by_holder = {}
        for tid in sorted(titles):
            t = titles[tid]
            if t.get("holder") and not t.get("is_player"):
                by_holder.setdefault(t["holder"], []).append(t)
        player_holders = {t["holder"] for t in titles.values()
                          if t.get("is_player") and t.get("holder")}
        for h in player_holders:
            by_holder.pop(h, None)
        holders = sorted(by_holder)
        _sp = _sites_pass._pass(conn)
        if _sp is not None:
            _sp["holders"] = holders
            _sp["landless_holders"] = [
                h for h in holders
                if not any(t["tier"] == "Count" and t["id"] in demesne
                           and demesne[t["id"]].get("county") for t in by_holder[h])
            ]
        from db import temperament
        vals_all = temperament.values_for(conn, holders) if holders else {}
        martial_all = _martials(conn, holders)
        at_war = _wars_by_top(conn)
        strengths = realm_strengths(titles, lieges)
        try:
            # the war chests of the rulers who are PREPARING a war (war-ambition P1): one read a
            # month; P2 reads the same ambitions (stage, target) for the host he raises
            from db import war_engine as _we_amb
            war_st = _we_amb._load_state(conn)
            amb_goals = _we_amb.ambition_goals(war_st)
        except Exception:
            _we_amb, war_st, amb_goals = None, {}, {}
        try:
            from db import manpower
            mst = manpower.load_state(conn)
        except Exception:
            mst = {"counties": {}}
        people_of = mst.get("counties") or {}
        tax_rates = state.get("tax") or {}
        tax_next = state.setdefault("tax_next", {})
        unrest = state.get("unrest") or {}
        county_owner = {}       # county loc id -> (county title, holder)
        for tid, drow in demesne.items():
            t = titles.get(tid)
            if t and drow.get("county"):
                county_owner[drow["county"]] = (tid, t.get("holder"), bool(t.get("is_player")))

        # P7b: prospectors back from the NPC lords' counties, and the month's chance finds (all in memory)
        _settle_prospects(conn, state, county_owner, player_holders, d_ord)
        _chance_finds(conn, state, county_owner, people_of, county_blobs, d_ord, mkey)

        def _blob(county):
            b = county_blobs.get(county)
            if not isinstance(b, dict):
                b = county_blobs[county] = {}
            return b

        # 1) The works in hand, one month on (scarcity v2.4): the instalment that falls due on a
        #    new month, the materials the store can spare, and - when the days are done and the
        #    materials are in - the last instalment and the building. A work whose instalment the
        #    pool cannot meet is pushed back a month (a miss); STALL_LIMIT misses in a row abandon
        #    it and what was paid is lost. The county keeps a finished work whoever holds it now.
        by_top_ids = {}
        for hid, hheld in by_holder.items():
            by_top_ids[hid] = [x["id"] for x in sorted(
                hheld, key=lambda t: (-_TIER_ORDER.get(t["tier"], 0), t["id"]))]
        for county in sorted(building):
            rec = building[county]
            key = rec.get("key")
            if key not in fw.WORKS:
                building.pop(county, None)
                continue
            spec = fw.WORKS[key]
            owner = county_owner.get(county)
            holder_now = owner[1] if owner and not owner[2] else None
            ctitle_now = owner[0] if owner else rec.get("title")
            # payers: the county's own title, then his highest title, then the rest
            payers = []
            if not (owner and owner[2]):          # a player's county now: no NPC purse pays
                for p in [ctitle_now] + list(by_top_ids.get(holder_now, [])):
                    if p and p not in payers:
                        payers.append(p)
            months_w = int(rec.get("months") or spec["months"])
            inst_w = int(rec.get("inst_d") or spec["inst_d"])
            inst_n = int(rec.get("inst_n") or 1)

            def _miss(push=True, county=county, rec=rec, key=key):
                rec["stalled"] = int(rec.get("stalled") or 0) + 1
                if push:
                    rec["done_day"] = int(rec.get("done_day") or d_ord) + NPC_PAUSE_DAYS
                if rec["stalled"] >= fw.STALL_LIMIT:
                    building.pop(county, None)
                    if isinstance(econ_st, dict):
                        fw._clear_work_extra_want(econ_st, county, key)
                    ai_log(state, d_ord, "work_abandoned", top=rec.get("top"), county=county,
                           key=key, lost=sum(int(v) for v in (rec.get("paid") or {}).values()))
                    return True
                return False

            if rec.get("inst_month") != mkey:
                outstanding = int(rec.get("due") or 0) > 0
                rec["inst_month"] = mkey
                if not outstanding and inst_n < months_w - 1                         and int(rec.get("done_day") or 0) > d_ord:
                    rec["due"] = min(inst_w, max(0, int(spec["cost_d"]) - sum(
                        int(v) for v in (rec.get("paid") or {}).values())))
                due = int(rec.get("due") or 0)
                if due > 0:
                    taken = _pool_pay(titles, gold_delta, payers, due)
                    if taken:
                        for p, amt in taken.items():
                            rec.setdefault("paid", {})[p] = rec["paid"].get(p, 0) + amt
                        _folk_credit(res, county, sum(taken.values()))   # the county's labour
                        rec["inst_n"] = inst_n = inst_n + 1
                        rec.pop("due", None)
                        rec["stalled"] = 0
                    else:
                        _miss()           # paused: no materials, no building this month
                        continue
            elif int(rec.get("due") or 0) > 0:
                continue
            missing = {}
            if isinstance(econ_st, dict) and (rec.get("materials") or {}):
                try:
                    missing = _npc_buy_materials(econ, fw, econ_st, county, rec, titles,
                                                 gold_delta, payers, res)
                except Exception as exc:
                    print(f"[ruler_ai] materials for {key} at {county} skipped: {exc}")
                    missing = {g: u for g, u in (rec.get("materials") or {}).items()}
            if int(rec.get("done_day") or 0) > d_ord:
                continue
            if missing:
                rec["mat_wait"] = int(rec.get("mat_wait") or 0) + 1
                if rec["mat_wait"] > NPC_MAT_WAIT_MONTHS:
                    building.pop(county, None)
                    fw._clear_work_extra_want(econ_st, county, key)
                    ai_log(state, d_ord, "work_abandoned", top=rec.get("top"), county=county,
                           key=key, why="materials")
                continue
            owed = int(spec["cost_d"]) - sum(int(v) for v in (rec.get("paid") or {}).values())
            if owed > 0:
                taken = _pool_pay(titles, gold_delta, payers, owed)
                if not taken:
                    rec["due"] = owed
                    _miss(push=False)        # the finished work waits, paused, for its last instalment
                    continue
                for p, amt in taken.items():
                    rec.setdefault("paid", {})[p] = rec["paid"].get(p, 0) + amt
                _folk_credit(res, county, sum(taken.values()))           # the last instalment
            building.pop(county, None)
            if isinstance(econ_st, dict):
                fw._clear_work_extra_want(econ_st, county, key)
            blob = _blob(county)
            works = fw.works_of(blob)
            from db import work_sites
            if key not in works["built"] or key.startswith("ind:") or key in work_sites.EXTRACTIVE_KEYS:
                fw.mark_built(works, key, int(rec.get("done_day") or d_ord), where=rec)
                res["descriptors"].append({"kind": "works_done", "key": key, "site_id": rec.get("site_id"),
                                           "place_id": rec.get("place_id"),
                                           "slot_index": rec.get("slot_index"), "county_id": county})
                blob["works"] = works
                res["blobs"].add(county)
                ctitle = (county_owner.get(county) or (rec.get("title"),))[0] or rec.get("title")
                if ctitle:
                    fw.built_side_effects(
                        state, ctitle, "Count", key, npc=True,
                        conn=conn, county_id=county,
                        econ_st=ctx.get("econ") if isinstance(ctx.get("econ"), dict) else None,
                        works=works, site_id=rec.get("site_id"),
                        place_id=rec.get("place_id"),
                    )
                if key == "harbour":
                    # the port cache is dropped AFTER the commit carries the new blob (after_commit)
                    res["descriptors"].append({"kind": "ports_changed", "county": county})

        # 2) Upkeep of built works, customary rate, for every NPC county.
        rate = fw.REPAIRS_RATE["customary"]
        for county, (ctid, holder, is_pl) in sorted(county_owner.items()):
            if is_pl or not holder:
                continue
            built = fw.works_of(county_blobs.get(county))["built"]
            up = sum(int(round(fw.WORKS[k]["cost_d"] * rate)) for k in built if k in fw.WORKS)
            if up and ctid in gold_delta:
                # out of what his purse holds (the county's title, then his others): a broke lord's works
                # go unmended rather than his chest going under nothing (fix1: that was a mint)
                payers = [ctid] + [x for x in by_top_ids.get(holder, []) if x != ctid]
                paid_up = _pool_pay_part(titles, gold_delta, payers, up)
                _folk_credit(res, county, paid_up)    # the upkeep is the county's labour (was: burned)

        # 2b) Project loans in service (scarcity v2.7 / F15): the month's instalment of every
        #     ruler's loan, out of his pooled purse and into the LENDER's purse (module_stmts
        #     ride the month's one transaction; nothing is minted - the principal left that
        #     purse). A lender who has died hands the loan to his heir, else it is forgiven. An
        #     instalment the pool cannot meet (or any in receivership, where the creditors hold
        #     the purse) is MISSED: it falls into the distress debt and the ladder takes it from
        #     there. A loan with no module_stmts to carry the credit is not served (probes).
        module_stmts = ctx.get("module_stmts")
        store_ = state.get(npc_debt.STORE_KEY) or {}
        in_service = [t_ for t_ in sorted(store_)
                      if isinstance(store_[t_], dict) and store_[t_].get(npc_debt.PROJECT_KEY)]
        if in_service and module_stmts is not None:
            from db import finance_loans
            alive_of = _lenders_alive(conn, [store_[t_][npc_debt.PROJECT_KEY].get("lender")
                                             for t_ in in_service])
            for tid_ in in_service:
                rec_ = store_.get(tid_)
                pl = rec_.get(npc_debt.PROJECT_KEY) if rec_ else None
                if not pl or pl.get("last_m") == mkey:
                    continue
                t_ = titles.get(tid_)
                holder_ = (t_ or {}).get("holder")
                if not t_ or (holder_ and holder_ not in by_holder):
                    # the seal is a player's now, or gone from the books: the lender writes it off
                    left_ = npc_debt.forgive_project_loan(state, tid_, d_ord,
                                                          "the title left the NPC books")
                    ai_log(state, d_ord, "loan_forgiven", top=tid_, lender=pl.get("lender"),
                           left=left_, why="the title left the NPC books")
                    continue
                if not holder_:
                    continue                    # vacant: nobody to pay this month
                held_ = by_holder[holder_]
                top_now = max(held_, key=lambda x: (_TIER_ORDER.get(x["tier"], 0), x["id"]))["id"]
                if top_now != tid_:
                    npc_debt.merge_into(state, tid_, top_now, d_ord)   # he rose: one purse, one record
                    tid_ = top_now
                    rec_ = store_.get(tid_)
                    pl = rec_.get(npc_debt.PROJECT_KEY) if rec_ else None
                    if not pl or pl.get("last_m") == mkey:
                        continue
                lender = str(pl.get("lender") or "")
                alive, lname = alive_of.get(lender, (False, ""))
                if not alive:
                    heir = finance_loans._heir_of(conn, lender)
                    h_alive, h_name = _lenders_alive(conn, [heir]).get(heir, (False, "")) \
                        if heir else (False, "")
                    if h_alive:
                        pl["lender"], pl["lender_name"] = heir, h_name
                        lender = heir
                    else:
                        left_ = npc_debt.forgive_project_loan(state, tid_, d_ord,
                                                              "the lender died with no heir")
                        ai_log(state, d_ord, "loan_forgiven", ruler=holder_, top=tid_,
                               lender=lender, left=left_, why="the lender died with no heir")
                        continue
                s_ = npc_debt.service_due(state, tid_)
                if not s_:
                    continue
                payers = [tid_] + [x["id"] for x in sorted(held_, key=lambda x: x["id"])
                                   if x["id"] != tid_]
                taken = {} if npc_debt.status_of(state, tid_) == npc_debt.BANKRUPT \
                    else _pool_pay(titles, gold_delta, payers, s_["pay"])
                if taken:
                    module_stmts.append(_credit_stmt(lender, s_["pay"]))
                r_ = npc_debt.apply_service(state, tid_, d_ord, mkey, bool(taken))
                if r_ is None:
                    continue
                if taken:
                    if r_["cleared"]:
                        ai_log(state, d_ord, "repaid", ruler=holder_, top=tid_, lender=lender,
                               principal=int(pl.get("principal_d") or 0), work=pl.get("work"),
                               months=int(pl.get("paid_m") or 0))
                else:
                    ai_log(state, d_ord, "loan_missed", ruler=holder_, top=tid_, lender=lender,
                           due=int(s_["pay"]), debt=npc_debt.debt_of(state, tid_),
                           missed=int(pl.get("missed") or 0))

        # 2b) The AI spymasters' covert wages out of the pooled purse (C6a).
        if ctx.get("module_stmts") is not None:
            try:
                from db import spy_staff as _sp_ai
                _sp_ai.settle_npc_stipends(
                    conn, state, titles, by_holder, gold_delta, mkey,
                    ctx.get("module_stmts"), _pool_pay, _credit_stmt)
            except Exception as exc:
                print(f"[ruler_ai] spy stipends skipped: {exc}")

        # 3) Each ruler's month.
        court_debtors = {r_.get("debtor") for r_ in (state.get("loans") or {}).values()
                         if isinstance(r_, dict) and r_.get("kind") == "court"}
        lend = {}                      # the merchants' purses, read once and only if someone borrows
        council_due = []
        year = int(d.year)
        for holder in holders:
            held = by_holder[holder]
            # The top title is finance_engine's own (tier, then the greatest id):
            # the household bill, the debt and the policy table all live on it.
            top = max(held, key=lambda t: (_TIER_ORDER.get(t["tier"], 0), t["id"]))
            tid = top["id"]
            vals = vals_all.get(holder) or {}
            martial = martial_all.get(holder, 8)
            rm = rulers_mem.setdefault(tid, {})
            counties = [(t["id"], demesne[t["id"]]["county"]) for t in held
                        if t["tier"] == "Count" and t["id"] in demesne
                        and demesne[t["id"]].get("county")]
            pool = [tid] + [c for c, _ in counties if c != tid]
            gold = sum(int(titles[p]["gold"]) + int(gold_delta.get(p, 0)) for p in pool)
            net = sum(int(gold_delta.get(p, 0)) for p in pool)   # the month so far
            household = int(top.get("_wages") or 0) + int(top.get("_lights") or 0)
            goal = int(amb_goals.get(tid, 0))
            if goal or "chest_goal" in rm:
                rm["chest_goal"] = goal       # npc_sinks reads it back (chest_goal_of)
            threat_now = sensed_threat(state, tid, d_ord)
            chest_floor = war_chest_of(strengths.get(tid, 0), goal)
            if threat_now:
                chest_floor = max(chest_floor, int(1.25 * war_chest_of(strengths.get(tid, 0))))
            reserve = reserve_of(vals, household, net, chest_floor)
            spendable = gold - reserve
            # Retrenchment & recovery (M1a): the months under reserve are counted here, in memory; the
            # step itself is carried out after the commit (retrench_courts)
            retrench_month(state, rm, tid, holder, gold, reserve, household, d_ord,
                           (demesne.get(tid) or {}).get("county") or (counties[0][1] if counties else ""),
                           res)
            # A lord with a court loan pays it back out of what his chest holds above his reserve
            # (court_repay, after the commit); the reserve is read here, where it is known
            if holder in court_debtors:
                res["descriptors"].append({"kind": "court_repay", "ruler": holder, "top": tid,
                                           "reserve": int(reserve)})
            # A lord under his reserve who owes arrears or cannot meet his month may borrow from his own
            # court (M4); queued here, struck after the commit BEFORE the retrenchment step (court_loans)
            if gold < reserve:
                # A lord short in his chest first tops it up from his own purse (privy_draws, after
                # the commit): one man, one store - a full purse never sits beside a cut household
                res["descriptors"].append({"kind": "privy_topup", "ruler": holder, "top": tid,
                                           "need_d": int(reserve - gold)})
                try:
                    from db import finance_loans
                    cn = finance_loans.court_loan_need(
                        conn, state, {"id": tid, "holder_cid": holder, "tier": top["tier"]},
                        gold=gold, reserve=reserve, net=net, household=household)
                    if cn["needs"]:
                        res["descriptors"].append({
                            "kind": "court_loan", "ruler": holder, "top": tid,
                            "need_d": int(cn["need_d"]),
                            "ceiling_d": int(finance_loans.CEILING_MONTHS["court"]
                                             * max(int(household), finance_loans.MIN_CEILING))})
                except Exception as exc:
                    print(f"[ruler_ai] court loan need skipped: {exc}")
            fighting = tid in at_war or _realm_top(lieges, tid) in at_war
            if top["tier"] in _subsidy.KINGS:
                # A king (or emperor) with a cause may ask his realm for a subsidy (M5): by temperament,
                # a keyed roll; the ask only opens the record - the coin is struck after the commit.
                try:
                    if sub_wars is None:
                        from db import war_engine as _we_sub
                        sub_wars = _we_sub.active_wars(conn)
                    cause_s = _subsidy.decide_npc(conn, holder, vals, state, d_ord, wars=sub_wars,
                                                  war_st=war_st)
                    if cause_s:
                        got_s = _subsidy.ask(conn, holder, cause_s, d_ord, state, wars=sub_wars, war_st=war_st)
                        if got_s.get("ok"):
                            ai_log(state, d_ord, "subsidy_ask", ruler=holder, top=tid, cause=cause_s)
                except Exception as exc:
                    print(f"[ruler_ai] subsidy ask skipped: {exc}")
            choices = []

            # The table (macro-economy M4 / M1.2): lean in debt or after three
            # months of a customary-table loss, lordly when rich, else
            # customary; three months between changes. The month's NET is
            # judged at the CUSTOMARY bill (net + the bill charged - the
            # customary bill), so a lean table that mends the books does not
            # flap straight back and a lordly one is not read as a loss. The
            # bill reads state["policy"][top]["table"] next month.
            status = npc_debt.status_of(state, tid)
            cust = int(top.get("_cust") or 0)
            net_c = net + household - cust if cust > 0 else net
            lag = restraint_lag(vals)
            run_n = TABLE_NET_NEG_MONTHS + lag
            rm["net_c"] = (list(rm.get("net_c") or []) + [net_c])[-(TABLE_NET_NEG_MONTHS
                                                                     + RESTRAINT_LAG_MAX):]
            rm["intake"] = (list(rm.get("intake") or []) + [net + household])[-INTAKE_KEEP:]
            net_neg = (len(rm["net_c"]) >= run_n
                       and all(x < 0 for x in rm["net_c"][-run_n:]))
            _drec = (state.get("npc_debt") or {}).get(tid) or {}
            debt_months = ((d_ord - int(_drec.get("since") or 0)) // 30
                           if _drec.get("since") else 0)
            cur_table = ((state.get("policy") or {}).get(tid) or {}).get("table", "customary")
            if cur_table not in fpol.TABLE_BOARD_MULT:
                cur_table = "customary"
            last_t = rm.get("table_month")
            if last_t is None or m_idx - int(last_t) >= TABLE_HOLD_MONTHS:
                want_t = table_choice(vals, status, net_neg, gold, cust, cur_table,
                                      debt_months=debt_months)
                if want_t != cur_table:
                    state.setdefault("policy", {}).setdefault(tid, {})["table"] = want_t
                    rm["table_month"] = m_idx
                    ai_log(state, d_ord, "table", ruler=holder, top=tid, frm=cur_table,
                           to=want_t, status=status, net_neg=net_neg)

            # Tax, per demesne county, with the three-month hold.
            tm = rm.setdefault("tax_month", {})
            u3 = rm.setdefault("unrest3", {})
            dearth_now = False
            for ctid, _county in counties:
                u_now = int(unrest.get(ctid, 0))
                hist = (list(u3.get(ctid) or []) + [u_now])[-3:]
                u3[ctid] = hist
                band = (econ.band_of(econ_st, _county)
                        if isinstance(econ_st, dict) else ec.BAND_ENOUGH)
                if band in (ec.BAND_DEARTH, ec.BAND_FAMINE):
                    dearth_now = True
                cur = tax_rates.get(ctid, "customary")
                if band in (ec.BAND_DEARTH, ec.BAND_FAMINE) and (
                        cur == "harsh" or tax_next.get(ctid) == "harsh"):
                    tax_next[ctid] = "customary"
                    tm[ctid] = m_idx
                    continue
                last = tm.get(ctid)
                if last is not None and m_idx - int(last) < TAX_HOLD_MONTHS:
                    continue
                relent = rm.setdefault("tax_relent", {})
                relented = (relent.get(ctid) is not None
                            and m_idx - int(relent[ctid]) < TAX_RELENT_MONTHS)
                want = tax_choice(vals, u_now, hist, gold, reserve, band=band,
                                  cur=cur, relented=relented)
                if want != cur and want in fm.TAX_MULT:
                    tax_next[ctid] = want
                    tm[ctid] = m_idx
                    if want == "light":
                        relent[ctid] = m_idx
                    if want == "harsh":
                        choices.append("treasury")
                    try:        # the ruler keeps the decision (ruler_mind: only if it touches the lord)
                        # (the month's pass is inside the finance transaction: no DDL here)
                        from db import ruler_mind, decisions as _dec, finance_works as _fwn
                        if _dec.ready(conn):
                            ruler_mind.note(
                                conn, holder, "set_tax",
                                {"what": f"set the tax of {_fwn._county_name(conn, _county)}",
                                 "from": cur, "to": want})
                    except Exception as _rmx:
                        print(f"[ruler_ai] tax decision not kept: {_rmx}")

            # The tallage (v2.19 P3, Revision 1 item 3): a lord whose chest is under his reserve may lay it on
            # the folk of his RICHEST county (the most coin a head in their purse), by his temper. It is struck
            # in memory through the month's own tallies (finance_policy.npc_tallage -> finance_engine._folk_take:
            # what the folk hold less what the render has already asked of them), the coin credited to that
            # county's title; the folk's debit rides the post-commit apply with the render's. Never the
            # player's `tallage` door from inside the month (it loads and saves state of its own).
            folk_taken = ctx.get("folk_taken")
            if gold < reserve and isinstance(folk_taken, dict) and isinstance(econ_st, dict) and counties \
                    and h01(f"npc_tallage|{tid}|{mkey}") < fpol.npc_tallage_p(vals):
                tall = None
                for ctid_t, county_t in counties:
                    row_t = (econ_st.get("counties") or {}).get(county_t)
                    r_t = (ctx.get("render_of") or {}).get(ctid_t)
                    if not isinstance(row_t, dict) or not r_t or int(r_t.get("due_d") or 0) <= 0:
                        continue
                    have_t = int(row_t.get("folk_d") or 0) - int(folk_taken.get(county_t, 0))
                    if have_t <= 0:
                        continue
                    last_t = (state.get("tallaged") or {}).get(county_t)
                    if (last_t is not None and d_ord - int(last_t) < fpol.TALLAGE_COOLDOWN_D) \
                            or int(unrest.get(ctid_t, 0)) >= fpol.TALLAGE_UNREST_MAX:
                        continue
                    pc_t = have_t / float(max(1, econ.folk_people(econ_st, county_t)))
                    if tall is None or (pc_t, county_t) > (tall[0], tall[1]):
                        tall = (pc_t, county_t, ctid_t, int(r_t["due_d"]))
                if tall is not None:
                    _pc, county_t, ctid_t, ask_t = tall
                    got_t, short_t = fpol.npc_tallage(econ_st, folk_taken, state, county_t, ctid_t, ask_t,
                                                      d_ord)
                    if got_t > 0:
                        gold_delta[ctid_t] = int(gold_delta.get(ctid_t, 0)) + got_t
                        tp = ctx.get("tallage_paid")
                        if isinstance(tp, dict):
                            tp[county_t] = int(tp.get(county_t, 0)) + got_t
                        state.setdefault("unrest", {})[ctid_t] = min(
                            100, int(state["unrest"].get(ctid_t, 0)) + fpol.npc_tallage_unrest(ask_t, short_t))
                        gold += got_t
                        spendable = gold - reserve
                        ai_log(state, d_ord, "tallage", ruler=holder, top=tid, county=county_t,
                               asked=int(ask_t), taken=int(got_t))

            # Steward focus (v2 point 7): `stores` - keep grain - when the seat
            # barn is thin or a held county was in dearth/famine in two of the
            # last six months, else `accounts`; six months between changes.
            # NPCs never take `trade` (no carts of their own).
            rm["dearth"] = (list(rm.get("dearth") or []) + [1 if dearth_now else 0])[-FOCUS_WINDOW:]
            last_f = rm.get("focus_month")
            if last_f is None or m_idx - int(last_f) >= FOCUS_HOLD_MONTHS:
                seat = (getattr(conn, "__dict__", {}).get("_sov_title_seats") or {}).get(tid)
                heads = int(top.get("_heads") or 0)
                thin = bool(seat) and heads > 0 and isinstance(econ_st, dict) \
                    and econ.barn_food_pd(econ_st, seat) < heads * fm.EAT_DAYS_PER_HEAD_M
                want_f = ("stores" if (thin or sum(rm["dearth"]) >= FOCUS_DEARTH_MONTHS)
                          else "accounts")
                cur_f = fpol.policy_of(state, tid).get("focus", "accounts")
                if want_f != cur_f:
                    state.setdefault("policy", {}).setdefault(tid, {})["focus"] = want_f
                    rm["focus_month"] = m_idx
                    ai_log(state, d_ord, "focus", ruler=holder, top=tid, frm=cur_f,
                           to=want_f, thin=bool(thin), dearth_months=sum(rm["dearth"]))

            # The oversight of his stewards (v2 points 8, 5), decided here from
            # the month's own numbers and carried out AFTER the commit (every
            # Kuzu write; `day` passed explicitly): an ACUTE review of the
            # steward's seat when the realm is bankrupt, a held county's graft
            # is 50 or more, or its three-month unrest is 60 or more - gated by
            # the ruler's temper (0.3 + rationality/200, keyed), a three-month
            # cooldown once he has looked; and a YEARLY audit by a rational or
            # just ruler whose most corrupt county is 40 or worse, or whose
            # intake fell a fifth on the year before.
            corr = {ctid: graft.corruption_of(county_blobs.get(cty)) for ctid, cty in counties}
            worst_c = max(sorted(corr), key=lambda c: corr[c]) if corr else ""
            trigger = ""
            if not counties:
                pass                # no county, no books for a steward to keep
            elif status == npc_debt.BANKRUPT:
                trigger = "bankrupt"
            elif corr and corr[worst_c] >= ACUTE_CORRUPTION:
                trigger = "corruption"
            elif any(len(u3.get(c) or []) >= 3 and sum(u3[c]) / float(len(u3[c])) >= ACUTE_UNREST3
                     for c, _cty in counties):
                trigger = "unrest"
            if trigger:
                last_rev = (state.get("council_review_last") or {}).get(holder)
                gate = _clamp(ACUTE_GATE_BASE + int(vals.get("rationality", 0) or 0) / 200.0,
                              0.05, 0.95)
                if (last_rev is None or m_idx - int(last_rev) >= ACUTE_COOLDOWN_MONTHS) \
                        and h01(f"ruler_ai_acute|{holder}|{mkey}") < gate:
                    state.setdefault("council_review_last", {})[holder] = m_idx
                    res["descriptors"].append({"kind": "acute_review", "ruler": holder,
                                               "top": tid, "why": trigger})
            if corr and int(rm.get("audit_year") or 0) < year \
                    and int(d.month) >= zlib.crc32(f"audit|{holder}".encode()) % 12 + 1 \
                    and (int(vals.get("rationality", 0) or 0) >= AUDIT_RATIONALITY
                         or int(vals.get("honour", 0) or 0) >= AUDIT_JUST_HONOUR):
                a_why = ("corruption" if corr[worst_c] >= AUDIT_CORRUPTION
                         else "render" if intake_fell(rm["intake"]) else "")
                if a_why:
                    rm["audit_year"] = year
                    res["descriptors"].append({"kind": "npc_audit", "ruler": holder,
                                               "top": tid, "county": worst_c, "why": a_why})

            # The host he raises for the war he is preparing (war-ambition P2): drill and
            # companies, paid to the folk, in memory; stood down when nothing asks for them and
            # the money is going. Billed before the works are weighed, so what he has left is
            # what the works see.
            amb_t = _we_amb.ambition_of(war_st, tid) if _we_amb is not None else None
            host = _npc_host(conn, {
                "titles": titles, "gold_delta": gold_delta, "state": state, "res": res,
                "econ_st": econ_st, "blobs": county_blobs, "tid": tid, "holder": holder,
                "tier": top["tier"], "rm": rm, "counties": counties, "pool": pool,
                "amb": amb_t, "fighting": fighting, "net": net, "gold": gold,
                "reserve": reserve_of(vals, household, net, war_chest_of(strengths.get(tid, 0))),
                "d_ord": d_ord})
            if host["marshal"] is False:
                # the host he wants has no marshal to drill it (dead, never seated, or a
                # prisoner): the seat is filled after the commit, as a vacant steward's is
                res["descriptors"].append({"kind": "marshal_fill", "ruler": holder, "top": tid})
            if host["spent"]:
                gold -= host["spent"]
                spendable = gold - reserve
            if ((state.get("military") or {}).get(tid) or {}).get("drill", "none") != "none" \
                    or rm.get("war_signs", {}).get("companies"):
                choices.append("arming")
            # at the stage "host" with no company slot free, the war work that gives one is the
            # goal (a muster yard or barracks): it draws on the war's money, not only on what is
            # spare, and he turns to it every month until it stands
            war_need = bool(amb_t and amb_t.get("stage") == "host" and host["slots_free"] is not None
                            and host["slots_free"] <= 0
                            and not any(b.get("top") == tid and b.get("key") in HOST_WORKS
                                        for b in building.values()))
            threat_def = bool(threat_now and not war_need
                              and not any(b.get("top") == tid and b.get("key") in ("walls",) + HOST_WORKS
                                          for b in building.values()))
            if war_need or threat_def:
                spendable = max(spendable, gold - reserve_of(
                    vals, household, net, war_chest_of(strengths.get(tid, 0))))

            # Works: at most one start a month - and only in a month his keyed roll says he
            # turns to building (his temper's chance), never while his realm is at war (the chest
            # is the host's), and never while he is in debt or bankrupt (B1's hand-off: a debtor
            # does not raise stone). Scarcity v2.4: of the economic works he ranks those he could
            # raise by their monthly return per penny and SAVES toward the best (rm["goal"])
            # rather than building whatever the roll lands on; a work with NPC_GOOD_ENOUGH of the
            # best return that he can afford now is built instead of waiting, and a goal further
            # off than NPC_SAVE_MAX_MONTHS is dropped for the best he can afford. He needs the
            # work's FULL cost beyond his reserve (NPC_BUILD_COVER), so the instalments never
            # catch him short; the first is paid now, the rest as the work goes (step 1).
            started = None
            pl_now = npc_debt.project_loan_of(state, tid)
            # one work at a time while a project loan stands (scarcity v2.7): the work it
            # raised is built before he starts another
            one_at_a_time = bool(pl_now) and any(b.get("top") == tid for b in building.values())
            if spendable > 0 and counties and not fighting \
                    and status == npc_debt.SOLVENT and not one_at_a_time \
                    and (war_need or threat_def or wants_to_build(tid, mkey, vals)):
                econ_w, war_w = works_weights(vals, martial)
                first = "war" if h01(f"ruler_ai_works|{tid}|{mkey}") * (econ_w + war_w) < war_w \
                    else "econ"
                order = [first, "econ" if first == "war" else "war"]
                order = [c for c in order
                         if (war_w if c == "war" else econ_w) >= WORKS_INCLINED_AT]
                if war_need or threat_def:
                    order = ["war"]             # the host's / defence's own work, whatever his bent for works
                from db import sites, work_sites
                hid_h = sites.hidden_ids(conn, viewer_cid=holder, state=state)   # H7: no seam he never found
                for cat in order:
                    keys = HOST_WORKS if war_need else (("walls",) + HOST_WORKS if threat_def else (WAR_WORKS if cat == "war" else ECON_WORKS))
                    cands = []
                    for ctid, county in counties:
                        if county in building:
                            continue
                        works = fw.works_of(county_blobs.get(county))
                        if works["active"]:
                            continue              # a player's work left standing
                        villages = int((demesne.get(ctid) or {}).get("Village") or 0)
                        for key in keys:
                            if key in works["built"] and key not in work_sites.EXTRACTIVE_KEYS:
                                continue          # H7: a second site or a deeper pit is resolve's call
                            if key == "ind:mine" and "mine_works" not in works["built"]:
                                continue          # one work: the first mine is mine_works
                            cost = int(fw.WORKS[key]["cost_d"])
                            nscore = 0.0
                            if str(key).startswith("ind:"):
                                nscore = (fw._work_need_score(econ_st, county, key)
                                          if isinstance(econ_st, dict) else 0.0)
                                if nscore <= 0.0:
                                    continue
                            if cat == "war":
                                if cost > spendable:
                                    continue
                                pay = 0.0
                            else:
                                pay = (fw.monthly_return_d(econ_st, county, key, villages,
                                                           **({"hidden": hid_h} if hid_h else {}))
                                       / float(max(1, cost))
                                       if isinstance(econ_st, dict) else 0.0)
                                if pay > 0.0 and _makes_unmet_want(econ_st, county, key):
                                    pay *= NPC_STAPLE_BONUS
                                if key == "granary" and pay <= 0.0:
                                    continue      # a granary is food security: only where the county is in want
                            cands.append((
                                -round(nscore, 2) if cat == "war" else -round(pay, 6),
                                h01(f"ruler_ai_pick|{tid}|{county}|{key}|{mkey}"),
                                ctid, county, key, cost,
                            ))
                    ranked = []
                    for cand in sorted(cands):
                        if _needs(conn, mem, state, cand[3], cand[4], m_idx, lord_cid=holder):
                            continue
                        ranked.append(cand)
                    if cat == "war":
                        if ranked:
                            _s, _r, ctid, county, key, cost = ranked[0]
                            started = (ctid, county, key, cost)
                    elif ranked:
                        best = ranked[0]
                        best_pay = -best[0]
                        good = [c for c in ranked
                                if -c[0] >= NPC_GOOD_ENOUGH * best_pay]
                        pick = next((c for c in good
                                     if c[5] * NPC_BUILD_COVER <= spendable), None)
                        if pick is None and pl_now is None and module_stmts is not None \
                                and isinstance(econ_st, dict):
                            # He cannot afford the best outright: a merchant's loan (scarcity
                            # v2.7 / F15) starts it now rather than a year of saving.
                            last3 = (rm.get("net_c") or [])[-3:]
                            pick = _borrow(
                                conn, state, econ_st, lend, good, spendable, net,
                                sum(last3) / float(max(1, len(last3))),
                                lag >= npc_debt.PROJECT_LOAN_RASH_LAG,
                                {cty for _t, cty in counties}, d_ord, mkey, holder, tid,
                                gold_delta, module_stmts, res)
                        if pick is None:
                            wait = (best[5] * NPC_BUILD_COVER - spendable) / float(max(1, net))
                            if wait > NPC_SAVE_MAX_MONTHS or net <= 0:
                                pick = next((c for c in ranked
                                             if c[5] * NPC_BUILD_COVER <= spendable), None)
                            if pick is None:
                                g = rm.get("goal") or {}
                                if (g.get("county"), g.get("key")) != (best[3], best[4]):
                                    rm["goal"] = {"county": best[3], "key": best[4],
                                                  "cost": int(best[5]), "since": d_ord}
                                    ai_log(state, d_ord, "goal", ruler=holder, top=tid,
                                           county=best[3], key=best[4], cost=int(best[5]))
                                choices.append("treasury")
                        if pick is not None:
                            _s, _r, ctid, county, key, cost = pick
                            started = (ctid, county, key, cost)
                    if started:
                        break
            if started:
                ctid, county, key, cost = started
                spec_k = fw.WORKS[key]
                first_d = int(spec_k["inst_d"])      # the first instalment (the whole cost under a month)
                paid = {}
                left = first_d
                # The county's own title, then the top, then his other counties;
                # the top carries whatever is still owed (the clamp undoes a
                # start that leaves any payer below nothing).
                payers = [ctid] + ([tid] if tid != ctid else []) \
                    + [c for c, _ in counties if c not in (ctid, tid)]
                for payer in payers:
                    have = max(0, int(titles[payer]["gold"]) + int(gold_delta.get(payer, 0)))
                    take = min(left, have)
                    if take > 0:
                        gold_delta[payer] -= take
                        paid[payer] = paid.get(payer, 0) + take
                        left -= take
                    if left <= 0:
                        break
                if left > 0:
                    gold_delta[tid] -= left
                    paid[tid] = paid.get(tid, 0) + left
                    left = 0
                eff_s = _steward_eff(state, tid)
                weeks = _weeks(spec_k, people_of.get(county), eff_s)
                # S3: skill saves materials, rounded once here (never in the purchase loop)
                mats = {g: max(1, int(round(int(u) * (1.0 - WASTE_CUT * eff_s / 20.0))))
                        for g, u in sorted((fw.WORK_MATERIALS.get(key) or {}).items())
                        if int(u) > 0}
                try:
                    from db import work_sites
                    w_res = work_sites.resolve(conn, state, county, key, lord_cid=holder)
                    where = w_res if w_res.get("ok") else {}
                except Exception:
                    where = {}
                building[county] = {"key": key, "done_day": d_ord + 7 * weeks,
                                    "start_day": d_ord, "title": ctid, "top": tid,
                                    "paid": paid, "months": int(spec_k["months"]),
                                    "inst_d": first_d, "inst_n": 1, "inst_month": mkey,
                                    "stalled": 0, "materials": mats, "got": {},
                                    "site_id": where.get("site_id"),
                                    "place_id": where.get("place_id"),
                                    "place_name": str(where.get("place_name") or ""),
                                    "slot_index": where.get("slot_index"),
                                    "where_text": str(where.get("where_text") or ""),
                                    "deepen": bool(where.get("deepen"))}
                rm["works_month"] = m_idx
                rm.pop("goal", None)
                res["starts"].append({"county": county, "top": tid, "paid": paid})
                # The first instalment is the county's labour. solvency may undo the start; its
                # undo_loans call then takes this credit back (undo_start_folk).
                _folk_credit(res, county, sum(paid.values()))
                res.setdefault("start_folk", {})[f"{county}|{tid}"] = sum(paid.values())
                choices.append("building")
            elif any(c in building for _t, c in counties):
                choices.append("building")

            # Prospectors (R4, P7b): a modest extra rung under the works - only in a month no work
            # was started, never in war or dearth or short of coin, never where one is already out.
            # The pay is the county's labour (folk credit), as a work's instalment is.
            if not started and not fighting and not war_need and not dearth_now                     and status == npc_debt.SOLVENT and counties:
                from db import prospect as _prospect
                pros = state.setdefault(_prospect.PROSPECTS_KEY, {})
                cost_p = int(_prospect.PROSPECT_COST_D)
                if spendable >= cost_p * 2 and h01(f"ruler_ai_prospect|{tid}|{mkey}") < PROSPECT_P:
                    pick_p = [cty for _t, cty in counties
                              if cty not in pros and cty not in building and _unfound(conn, state, cty, holder)
                              and cty in ((econ_st or {}).get("counties") or {})]   # no coin to a county nobody seeds
                    if pick_p:
                        cty_p = pick_p[min(len(pick_p) - 1, int(h01(f"ruler_ai_prospect_at|{tid}|{mkey}") * len(pick_p)))]
                        if _pool_pay(titles, gold_delta, pool, cost_p):
                            _folk_credit(res, cty_p, cost_p)
                            pros[cty_p] = {"title_id": str(tid), "lord_cid": str(holder),
                                           "started_day": int(d_ord),
                                           "due_day": int(d_ord) + 7 * _prospect.PROSPECT_WEEKS}
                            ai_log(state, d_ord, "prospect", ruler=holder, top=tid, county=cty_p)

            # Trains (scarcity v2.3): a solvent ruler with a glut in a held county rolls (his
            # temper's keyed chance) to send ONE sponsored train this month. The month only
            # leaves the MANDATE - his reserve, the most he may stake (what he has above it),
            # his counties, a deadline; merchant_travel._fill_mandates picks the run with the
            # merchants' own ranking in the weekly beat, pays the stake from his top title and
            # never below the reserve, and logs "sponsor" in npc_ai_log. Pure memory here.
            tmand = state.setdefault("train_mandates", {})
            if (counties and status == npc_debt.SOLVENT and spendable > 0
                    and isinstance(econ_st, dict) and tid not in tmand
                    and h01(f"ruler_ai_sponsor|{tid}|{mkey}") < sponsor_chance(vals)
                    and any(econ.surplus_goods(econ_st, cty) for _t, cty in counties)):
                tmand[tid] = {"holder": holder, "reserve": int(reserve), "max_d": int(spendable),
                              "counties": [cty for _t, cty in counties],
                              "month": mkey, "until": d_ord + SPONSOR_MANDATE_DAYS}

            # Arms share per demesne county (manpower's own state, after commit).
            want_arms = arms_target(vals, martial)
            for ctid, county in counties:
                p = people_of.get(county)
                if not p:
                    continue
                cur = int((p.get("target") or {}).get("arms", 10))
                if cur == want_arms:
                    if want_arms > ARMS_MIN:
                        choices.append("arming")
                    continue
                step = _clamp(want_arms - cur, -ARMS_STEP, ARMS_STEP)
                res["descriptors"].append({"kind": "arms", "county": county,
                                           "pct": int(cur + step), "top": tid})
                if step > 0:
                    choices.append("arming")
            if want_arms > ARMS_MIN:
                rm["arms_month"] = m_idx

            # Household knights target & delta wage (Knights II K2): static
            # quota + extra from spare coin above the reserve (never below
            # quota, never so many that 12 months of their wages would empty
            # the chest). Only the delta above the static quota is billed here
            # at a typical lance wage (knight + 3 guards); a negative delta
            # never refunds.
            gold_k = sum(int(titles[p]["gold"]) + int(gold_delta.get(p, 0)) for p in pool)
            q_k = int(fmil.base_retinue_cap(top["tier"]))
            target_k = knights_target_choice(
                vals, top["tier"], gold_k, reserve,
                cur=rm.get("knights_target"), status=status, dearth=dearth_now,
            )
            rm["knights_target"] = int(target_k)
            seat_k = (
                (demesne.get(tid) or {}).get("county")
                or (counties[0][1] if counties else "")
                or _home_county(conn, holder)
            )
            due_k = max(0, int(target_k) - q_k) * lance_wage()
            if due_k > 0 and seat_k:
                paid_k = _pool_pay_part(titles, gold_delta, pool, due_k)
                if paid_k > 0:
                    _folk_credit(res, seat_k, paid_k)
                    res.setdefault("knight_wages", {})[tid] = int(paid_k)

            # The yearly council review (rationality-weighted), after the commit.
            slot = zlib.crc32(f"council|{holder}".encode()) % 12 + 1
            if int(rm.get("council_year") or 0) < year and int(d.month) >= slot:
                council_due.append((h01(f"ruler_ai_council_order|{holder}|{mkey}"),
                                    holder, tid, vals))
            if fighting or threat_now:
                res["descriptors"].append({"kind": "faith_petition", "ruler": holder, "top": tid,
                                           "fighting": bool(fighting), "threat": bool(threat_now),
                                           "zeal": int(vals.get("zeal", 0) or 0)})

            # Focus: the month's dominant choice.
            if fighting:
                focus = "war"
            elif "building" in choices:
                focus = "building"
            elif "arming" in choices:
                focus = "arming"
            else:
                focus = "treasury"
            rm["focus"] = focus

        # Dearth/Famine & Wrecks by temper (Commodities W2, C1), in-memory,
        # after every ruler's tax/works/arms/focus has been decided.
        if isinstance(ctx_econ, dict):
            wrecks_by_county = {}
            wrecks_map = ctx_econ.get("wrecks")
            if isinstance(wrecks_map, dict) and wrecks_map:
                for wid in sorted(wrecks_map):
                    w = wrecks_map.get(wid)
                    if not isinstance(w, dict):
                        continue
                    if str(w.get("status") or "open") != "open":
                        continue
                    w_cid = str(w.get("county") or "")
                    if w_cid:
                        wrecks_by_county.setdefault(w_cid, []).append(wid)

            for holder in holders:
                held = by_holder[holder]
                top = max(held, key=lambda t: (_TIER_ORDER.get(t["tier"], 0), t["id"]))
                tid = top["id"]
                vals = vals_all.get(holder) or {}
                counties =[(t["id"], demesne[t["id"]]["county"]) for t in held
                            if t["tier"] == "Count" and t["id"] in demesne
                            and demesne[t["id"]].get("county")]
                pool = [tid] + [c for c, _ in counties if c != tid]
                for ctid, county in counties:
                    band = econ.band_of(ctx_econ, county)
                    if band in (ec.BAND_DEARTH, ec.BAND_FAMINE):
                        cur_gold = sum(
                            int(titles[p]["gold"]) + int(gold_delta.get(p, 0))
                            for p in pool
                        )
                        payer_tid = (
                            tid if (int(titles[tid]["gold"]) + int(gold_delta.get(tid, 0)))
                            >= (int(titles[ctid]["gold"]) + int(gold_delta.get(ctid, 0)))
                            else ctid
                        )
                        payer_gold = int(titles[payer_tid]["gold"]) + int(gold_delta.get(payer_tid, 0))
                        can_afford = cur_gold > 0 and payer_gold > 0
                        dkind = dearth_choice(vals, can_afford=can_afford)
                        if dkind:
                            out = _apply_econ_edict(
                                conn, holder,
                                payer_tid if dkind == "econ_buy_grain" else ctid,
                                {"kind": dkind, "args": {"county_id": county}},
                                ctx_econ, state, gold_delta, titles, d_ord, res,
                            )
                            if (not out.get("ok")
                                    and dkind == "econ_open_barn"
                                    and can_afford
                                    and int(vals.get("rationality", 0) or 0) >= DEARTH_RATIONALITY
                                    and int(vals.get("greed", 0) or 0) < DEARTH_GREED):
                                _apply_econ_edict(
                                    conn, holder, payer_tid,
                                    {"kind": "econ_buy_grain", "args": {"county_id": county}},
                                    ctx_econ, state, gold_delta, titles, d_ord, res,
                                )
                    for wid in wrecks_by_county.get(county, ()):
                        w = (ctx_econ.get("wrecks") or {}).get(wid)
                        if not isinstance(w, dict) or str(w.get("status") or "open") != "open":
                            continue
                        wkind = wreck_choice(vals)
                        _apply_econ_edict(
                            conn, holder, ctid,
                            {"kind": wkind, "args": {"wreck_id": wid}},
                            ctx_econ, state, gold_delta, titles, d_ord, res,
                        )

        # Largesse (macro-economy M1.3): a liege whose pooled treasury holds more
        # than 24 months of his household gives 1% of the excess a month to his
        # direct vassals' top titles, split by their intake, so money flows down
        # the chain. Each recipient's ruler thinks a little better of him
        # (+1 OPINION_OF, at most +40 a pair over all time - state["largesse_op"]);
        # the opinion is a Kuzu write, so it goes after the commit. After the
        # dearth edicts, so a gift never starves a county's grain purchase.
        top_of_holder = {h: max(by_holder[h], key=lambda t: (_TIER_ORDER.get(t["tier"], 0), t["id"]))
                         for h in holders}
        vassals = {}
        for vt in sorted(lieges):
            vtitle, ltitle = titles.get(vt), titles.get(lieges[vt])
            vh = (vtitle or {}).get("holder")
            lh = (ltitle or {}).get("holder")
            if vh and lh and vh != lh and vh in by_holder and lh in by_holder:
                vassals.setdefault(lh, set()).add(vh)
        for lh in sorted(vassals):
            ltop = top_of_holder[lh]
            lgold = sum(int(titles[t["id"]]["gold"]) + int(gold_delta.get(t["id"], 0))
                        for t in by_holder[lh])
            give = largesse_of(lgold, int(ltop.get("_cust") or 0))
            if give <= 0:
                continue
            recips = sorted(vassals[lh])
            weights = []
            for vh in recips:
                vtop = top_of_holder[vh]
                intake = sum(int(gold_delta.get(t["id"], 0)) for t in by_holder[vh]) \
                    + int(vtop.get("_wages") or 0) + int(vtop.get("_lights") or 0)
                weights.append(max(0, intake))
            if sum(weights) <= 0:
                weights = [1] * len(recips)
            shares = [give * w // sum(weights) for w in weights]
            shares[0] += give - sum(shares)          # the dust goes to the first
            paid = 0
            for vh, share in zip(recips, shares):
                if share <= 0:
                    continue
                rtid = top_of_holder[vh]["id"]
                gold_delta[rtid] = int(gold_delta.get(rtid, 0)) + share
                paid += share
                lop = state.setdefault("largesse_op", {})
                key = f"{vh}>{lh}"
                if int(lop.get(key, 0)) < LARGESSE_OPINION_CAP:
                    lop[key] = int(lop.get(key, 0)) + 1
                    res["descriptors"].append({"kind": "largesse_op", "frm": vh, "to": lh})
            if paid:
                gold_delta[ltop["id"]] = int(gold_delta.get(ltop["id"], 0)) - paid
                ai_log(state, d_ord, "largesse", giver=lh, top=ltop["id"], paid=paid,
                       vassals=len(recips))

        for _r, holder, tid, vals in sorted(council_due)[:COUNCIL_REVIEW_MAX]:
            rm = rulers_mem.setdefault(tid, {})
            p = _clamp(0.5 + vals.get("rationality", 0) / 200.0, 0.1, 0.95)
            if h01(f"ruler_ai_council|{holder}|{year}") >= p:
                rm["council_year"] = year      # he does not look this year
                continue
            res["descriptors"].append({"kind": "council_review", "ruler": holder,
                                       "top": tid})
        return res
    finally:
        _sites_pass.end_pass(conn)
        if isinstance(cdict, dict):
            if had_live:
                cdict["_sov_econ_live"] = prev_live
            else:
                cdict.pop("_sov_econ_live", None)


def blob_stmts(county_blobs, res):
    """The county blob writes this module's month changed, in the shape the
    month's dedupe keeps (the LAST write per county wins): finance_engine
    appends these after every other module's statements."""
    out = []
    for county in sorted((res or {}).get("blobs") or ()):
        blob = county_blobs.get(county)
        if isinstance(blob, dict):
            import json
            out.append(("MATCH (l:LocationNode {id: $id}) SET l.blob = $b",
                        {"id": county, "b": json.dumps(blob)}))
    return out


# ---------------------------------------------------------------------------
# Step 4: the NPC solvency clamp (AFTER the steward's skim, F11)
# ---------------------------------------------------------------------------

def solvency(titles, gold_delta, state, res):
    """The NPC purse law, no longer a gift (macro-economy M1/M2).

    1. This month's AI starts are undone first when the payer's RULER is short
       once his purse is pooled (the cost comes back to every payer, the
       building record goes).
    2. Every ruler's purse is POOLED: the standing gold and the month of each
       subordinate title he holds is swept into his TOP title (the highest
       tier, then the greatest id - the wages' own rule).
    3. The top's month is judged by `npc_debt.settle` (review-fix H2, 10-25):
       his household was paid only what the pool held, so a shortfall is WAGES
       OWED to his men (wages_pay's arrears); the ladder - indebted, receivership,
       his sworn men leaving - is read off those arrears against his income, and
       every status change is logged. Nothing is minted or burned here: no coin
       is lifted into a short purse and no repayment leaves to nobody.
    `res["npc"]` (from finance_engine) carries the month's day, each ruler's
    income / coin render / household and his counties; without it the
    arithmetic still runs with nothing known (the floor income).
    Returns the tops whose shortfall became debt (or unpaid men)."""
    from db import npc_debt
    building = ((state.get(STATE_KEY) or {}).get("building")) or {}
    npc = (res or {}).get("npc") or {}

    def bal(tid):
        t = titles.get(tid)
        if not t or t.get("is_player"):
            return 0
        return int(t["gold"]) + int(gold_delta.get(tid, 0))

    # The pools: non-player holders' titles under the engine's own top rule;
    # a vacant or holderless title is a purse of its own.
    held_by = {}
    for tid in sorted(titles):
        t = titles[tid]
        if t.get("is_player"):
            continue
        held_by.setdefault(t.get("holder") or ("~" + tid), []).append(tid)
    top_of = {}
    pools = {}
    for key, tids in held_by.items():
        top = max(tids, key=lambda x: (_TIER_ORDER.get(titles[x].get("tier"), 0), x))
        pools[top] = tids
        for x in tids:
            top_of[x] = top

    def pool_bal(tid):
        top = top_of.get(tid)
        return sum(bal(x) for x in pools.get(top, [tid])) if top else bal(tid)

    for st in list((res or {}).get("starts") or []):
        paid = st.get("paid") or {}
        if any(pool_bal(p) < 0 for p in paid):
            for p, amt in paid.items():
                gold_delta[p] = int(gold_delta.get(p, 0)) + int(amt)
            rec = building.get(st["county"])
            if rec and rec.get("top") == st.get("top"):
                building.pop(st["county"], None)
            res["starts"].remove(st)
            undo_loans(titles, gold_delta, state, res, st["county"], st.get("top"))
            rm = (((state.get(STATE_KEY) or {}).get("rulers") or {})
                  .get(st.get("top")) or {})
            if rm.get("focus") == "building":
                rm["focus"] = "treasury"

    # The sweep: one purse per ruler, on his top title.
    for top in sorted(pools):
        for x in pools[top]:
            if x == top:
                continue
            b = bal(x)
            if b:
                gold_delta[top] = int(gold_delta.get(top, 0)) + b
                gold_delta[x] = int(gold_delta.get(x, 0)) - b

    clamped = []
    day = int(npc.get("day_ord") or 0)
    mkey = str(npc.get("mkey") or "")
    stamp_ok = bool(mkey) and str(state.get(npc_debt.STAMP_KEY) or "") < mkey
    if mkey and stamp_ok:
        state[npc_debt.STAMP_KEY] = mkey
    income_of = npc.get("income_of") or {}
    coin_of = npc.get("coin_of") or {}
    cust_of = npc.get("cust_of") or {}
    hh_of = npc.get("hh_of") or {}
    counties_of = npc.get("counties_of") or {}
    short_of = npc.get("short_of") or {}
    holder_of = npc.get("holder_of") or {}
    unrest = state.setdefault("unrest", {})
    for top in sorted(pools):
        b = bal(top)
        if stamp_ok or not mkey:
            # review-fix H2: the ladder is read off the wages he owes his own men; it neither
            # takes from the purse nor lifts a shortfall into it (no coin made, none burned)
            r = npc_debt.settle(state, top, b, income_of.get(top, 0),
                                coin_of.get(top, 0), cust_of.get(top, 0),
                                hh_of.get(top, 0), day,
                                holder=holder_of.get(top) or (titles.get(top) or {}).get("holder"),
                                short=short_of.get(top, 0))
            gold_delta[top] = int(gold_delta.get(top, 0)) - r["take"] + r["lift"]
            if r["lift"]:
                clamped.append(top)
            if r["status"] == npc_debt.BANKRUPT:
                # The reeves press the folk of a realm in receivership.
                for ct in counties_of.get(top, ()):
                    unrest[ct] = max(0, min(100, int(unrest.get(ct, 0))
                                            + int(fm.BANKRUPT_UNREST)))
        elif b < 0:
            gold_delta[top] = int(gold_delta.get(top, 0)) - b   # a replay: purse law only
            clamped.append(top)
    for tid in sorted(titles):                    # any title left under nothing
        s = bal(tid)
        if s < 0:
            gold_delta[tid] = int(gold_delta.get(tid, 0)) - s
            if tid not in clamped:
                clamped.append(tid)
    return sorted(clamped)


# ---------------------------------------------------------------------------
# After the commit: arms shares and council swaps (F11)
# ---------------------------------------------------------------------------

def after_commit(conn, state, res, d, econ=None):
    """Run the month's descriptors once the account is committed. Arms
    through manpower's own state (one load, one save); council swaps through
    council_engine's appoint door with the month's live finance state (the
    caller saves it). Each guarded. `econ` is the econ state the pass holds (the merchant roster
    that tells a merchant's loan from a moneylender's); omitted, it is read."""
    descs = (res or {}).get("descriptors") or []
    for x in descs:
        if x.get("kind") == "works_done":     # H6: Mine Works raised, the plot built (blob committed)
            try:
                from db import finance_works as _fw
                _fw.after_built(conn, x.get("key"), x.get("site_id"), x.get("place_id"), x.get("slot_index"), county_id=x.get("county_id"))
            except Exception as exc:
                print(f"[ruler_ai] works raised skipped: {exc}")
    if any(x.get("kind") == "ports_changed" for x in descs):
        # an NPC ruler finished a harbour: the county blob that carries it is committed now, so
        # sea_lanes' cached port table can be dropped and rebuilt with the new port (scarcity v2.4)
        try:
            from db import finance_works as _fw
            _fw._invalidate_ports(conn)
        except Exception as exc:
            print(f"[ruler_ai] port cache not dropped: {exc}")
    # The loans a MONEYLENDER made (v2.19 P3, item 3: a rich miser lending from his own purse, ruler_ai._pick_lender)
    # are USURY, a deed the lender and the borrower both know (finance_loans.usury_for_loans); a merchant's
    # loan is not. The merchants are the econ roster's souls.
    loans = (res or {}).get("loans") or []
    if loans:
        try:
            from db import finance_loans
            roster = (econ if isinstance(econ, dict) else None)
            if roster is None:
                from db import econ as _econ_m
                roster = _econ_m.load(conn)
            merchant_ids = sorted({str(c) for lst in ((roster or {}).get("merchants") or {}).values()
                                   for c in (lst or ())})
            finance_loans.usury_for_loans(conn, loans, d.toordinal(), merchant_ids=merchant_ids)
        except Exception as exc:
            print(f"[ruler_ai] usury skipped: {exc}")
    if any(x.get("kind") == "protection_pass" for x in descs):
        try:
            from db import protection
            protection.run(conn, d.toordinal())
        except Exception as exc:
            print(f"[ruler_ai] protection pass skipped: {exc}")
    if any(x.get("kind") == "subsidy_collect" for x in descs):
        # The king's subsidy (M5): this month's third of every open levy, every pence by purse.transfer.
        try:
            from db import subsidy as _subsidy, econ as _econ_s
            roster_s = econ if isinstance(econ, dict) else None
            own_s = roster_s is None
            if own_s:
                roster_s = _econ_s.load(conn)
            for r_s in _subsidy.collect(conn, state, d, roster_s):
                ai_log(state, d.toordinal(), "subsidy_collect", **r_s)
            if own_s:
                _econ_s.save(conn, roster_s)
        except Exception as exc:
            print(f"[ruler_ai] subsidy collection skipped: {exc}")
    arms = [x for x in descs if x.get("kind") == "arms"]
    if arms:
        try:
            from db import manpower
            mst = manpower.load_state(conn)
            for x in arms:
                manpower.set_target(conn, mst, x["county"], "arms", x["pct"])
            manpower.save_state(conn, mst)
        except Exception as exc:
            print(f"[ruler_ai] arms skipped: {exc}")
    # The NPC ruler's levers' Kuzu writes (macro-economy M4): largesse's opinion
    # bumps, the audits (a thief put out), the acute steward reviews. Each with
    # `day` passed explicitly - a catch-up must not read GameState.current_date.
    day_ord = d.toordinal()
    borrowed = set()
    try:
        # his own purse first: a lord with a fat purse neither borrows nor turns his pages out
        descs_l, drawn = privy_draws(conn, descs, day_ord)
        for t_ in sorted(drawn):
            ai_log(state, day_ord, "privy_draw", top=t_)
        borrowed = court_loans(conn, state, descs_l, day_ord) | drawn
    except Exception as exc:
        print(f"[ruler_ai] court loans skipped: {exc}")
    try:
        court_repay(conn, state, descs, day_ord, f"{int(d.year):04d}-{int(d.month):02d}", skip=borrowed)
    except Exception as exc:
        print(f"[ruler_ai] court repay skipped: {exc}")
    try:
        # a lord who borrowed from his court this month is not cut this month (borrow first, cut second);
        # next month the loan stands ("not yet repaid"), so if he is still under, the cut goes on
        retrench_courts(conn, state, [x for x in descs
                                      if x.get("kind") in ("retrench_step", "retrench_recover")
                                      and not (x["kind"] == "retrench_step" and x["top"] in borrowed)],
                        day_ord)
    except Exception as exc:
        print(f"[retrench] pass skipped: {exc}")
    try:
        from db import wages_pay as _wp_q
        _wp_q.process_arrears_quits(conn, state, day=day_ord)
    except Exception as exc:
        print(f"[retrench] arrears quits skipped: {exc}")
    try:
        largesse_opinions(conn, [x for x in descs if x.get("kind") == "largesse_op"])
    except Exception as exc:
        print(f"[ruler_ai] largesse opinion skipped: {exc}")
    made = 0
    try:
        made += npc_audits(conn, state, [x for x in descs if x.get("kind") == "npc_audit"],
                           day_ord)
    except Exception as exc:
        print(f"[ruler_ai] npc audits skipped: {exc}")
    try:
        made += acute_reviews(conn, state, [x for x in descs if x.get("kind") == "acute_review"],
                              day_ord, budget=COUNCIL_SWAPS_PER_MONTH - made)
    except Exception as exc:
        print(f"[ruler_ai] acute reviews skipped: {exc}")
    try:
        fill_marshals(conn, state, [x for x in descs if x.get("kind") == "marshal_fill"], day_ord)
    except Exception as exc:
        print(f"[ruler_ai] marshal fill skipped: {exc}")
    reviews = [x for x in descs if x.get("kind") == "council_review"]
    if reviews:
        try:
            council_swaps(conn, state, reviews, day_ord, int(d.year), done=made)
        except Exception as exc:
            print(f"[ruler_ai] council swaps skipped: {exc}")
    deeds = [x for x in descs if x.get("kind") == "deed"]
    if deeds or (isinstance(state, dict) and state.get("econ_deed_queue")):
        try:
            from db import econ_edicts
            econ_edicts.flush_pending_deeds(conn, fin_state=state, descriptors=deeds)
        except Exception as exc:
            print(f"[ruler_ai] econ deeds skipped: {exc}")
    fp_ctx = [None]
    def _fp_ctx():
        if fp_ctx[0] is None:
            from db import war_engine as _we_fp
            fp_ctx[0] = _we_fp.WarContext(conn, int(day_ord))
        return fp_ctx[0]
    for x in (d_ for d_ in descs if d_.get("kind") == "faith_petition"):
        try:
            maybe_ai_faith_petition(conn, state, x["ruler"], x["top"], day_ord,
                                    zeal=x.get("zeal"), fighting=x.get("fighting"),
                                    threat=x.get("threat"), ctx=_fp_ctx)
        except Exception as exc:
            print(f"[ruler_ai] faith petition skipped: {exc}")


def council_swaps(conn, state, reviews, day, year, done=0):
    """Item 9: pre-select by ONE bulk read (every reviewed ruler's sitting
    lay councillors and their seat skill), then call appoint_candidates only
    for the worst-served seats, at most COUNCIL_SWAPS_PER_MONTH world-wide;
    a seat whose holder stands >= COUNCIL_SKILL_GAP below the best adult at
    court is swapped through council_engine.appoint (a sitting councillor
    trades seats; anyone else displaces the holder - a dismissal, a deed).
    `done`: swaps already made this month by the oversight (audits, acute
    reviews) - they share the world-wide budget. A steward disgraced for theft
    (state["disgraced_stewards"]) is never a candidate. Returns the swaps made."""
    from db import council_engine as ce
    from db import skills
    rulers_mem = state.setdefault(STATE_KEY, {}).setdefault("rulers", {})
    rulers = sorted({r["ruler"] for r in reviews})
    top_of = {r["ruler"]: r["top"] for r in reviews}
    sitting = {}            # ruler -> {seat: cid}
    for cid, ruler, roles in _rows(
            conn, "MATCH (c:Character) WHERE c.council_of IN $r AND "
                  "coalesce(c.is_dead, false) = false RETURN c.id, "
                  "c.council_of, c.roles ORDER BY c.id", {"r": rulers}):
        for role in roles or []:
            s = str(role).strip().lower()
            if s in COUNCIL_LAY_SEATS:
                sitting.setdefault(ruler, {}).setdefault(s, cid)
    holders = sorted({c for m in sitting.values() for c in m.values()})
    sk = skills.skills_of(conn, holders) if holders else {}
    worst = []
    for ruler in rulers:
        for seat, cid in sorted((sitting.get(ruler) or {}).items()):
            v = int((sk.get(cid) or {}).get(skills.SEAT_SKILL[seat], 0))
            worst.append((v, h01(f"ruler_ai_seat|{ruler}|{seat}|{year}"), ruler, seat, cid))
    worst.sort()
    picked, seen = [], set()
    for v, _t, ruler, seat, cid in worst:
        if ruler in seen:
            continue                  # one seat a ruler a year: his worst
        seen.add(ruler)
        picked.append((v, ruler, seat, cid))
    swaps = []
    tried = 0
    for v, ruler, seat, cid in picked:
        if (len(swaps) + int(done) >= COUNCIL_SWAPS_PER_MONTH
                or tried >= 2 * COUNCIL_SWAPS_PER_MONTH):
            break                     # the rest wait for next month's review
        tried += 1
        rulers_mem.setdefault(top_of[ruler], {})["council_year"] = year
        if v + COUNCIL_SKILL_GAP > 20:
            continue                  # nobody can be four better
        cands = ce.appoint_candidates(
            conn, ruler, seat, day=day, state=state, cap=10 ** 6,
            exclude=set((state.get("disgraced_stewards") or {}).get(ruler) or ())
        ).get("candidates") or []
        cands = [c for c in cands if not c.get("why_not")]
        if not cands:
            continue
        csk = skills.skills_of(conn, [c["cid"] for c in cands])
        best = max(cands, key=lambda c: (int((csk.get(c["cid"]) or {}).get(
            skills.SEAT_SKILL[seat], 0)), c["cid"]))
        bv = int((csk.get(best["cid"]) or {}).get(skills.SEAT_SKILL[seat], 0))
        if bv - v < COUNCIL_SKILL_GAP:
            continue
        r = ce.appoint(conn, ruler, seat, best["cid"], day=day, state=state)
        if r.get("ok"):
            swaps.append({"ruler": ruler, "seat": seat, "out": cid,
                          "in": best["cid"], "swap": r.get("swap") or ""})
    # rulers reviewed with no seat to judge are done for the year too
    for ruler in rulers:
        if ruler not in seen:
            rulers_mem.setdefault(top_of[ruler], {})["council_year"] = year
    return swaps


# ---------------------------------------------------------------------------
# After the commit: the NPC ruler's oversight (macro-economy M4)
# ---------------------------------------------------------------------------

def largesse_opinions(conn, descs):
    """+1 OPINION_OF the giver for each recipient's ruler (the cap was kept in
    month(), state["largesse_op"])."""
    from db import finance_engine as fe
    for x in descs:
        fe._bump_opinion(conn, x["frm"], x["to"], 1)


def _disgrace(state, ruler, cid):
    lst = state.setdefault("disgraced_stewards", {}).setdefault(ruler, [])
    if cid not in lst:
        lst.append(cid)


def _fill_steward(conn, state, ruler, day):
    """Seat a steward in a vacant seat: the best adult at court (skill as the
    ruler can judge it - the true stat, as the yearly review does), never a
    disgraced man and never a councillor trading seats; else a new officer
    minted for the seat keyed by the DAY (council_engine.mint_replacement - the
    plain mint is keyed on ruler + role and would find the dismissed man
    'already minted'). -> ("seated" | "minted" | "none", cid)."""
    from db import council_engine as ce
    from db import officer_missions as om
    from db import skills
    excl = set((state.get("disgraced_stewards") or {}).get(ruler) or ())
    cands = ce.appoint_candidates(conn, ruler, "steward", day=day, state=state,
                                  cap=10 ** 6, exclude=excl).get("candidates") or []
    cands = [c for c in cands if not c.get("why_not") and not c.get("swap")]
    if cands:
        csk = skills.skills_of(conn, [c["cid"] for c in cands])
        best = max(cands, key=lambda c: (int((csk.get(c["cid"]) or {}).get(
            skills.SEAT_SKILL["steward"], 0)), c["cid"]))
        r = ce.appoint(conn, ruler, "steward", best["cid"], day=day, state=state)
        if r.get("ok"):
            return "seated", best["cid"]
    cid = ce.mint_replacement(conn, ruler, "steward", salt=str(day), day=day)
    if cid and om.seat_holder(conn, ruler, "steward") == cid:
        return "minted", cid
    return "none", ""


def _fill_marshal(conn, state, ruler, day):
    """Seat a marshal where there is none free (the seat vacant, or its holder a
    prisoner): the best adult at court by his martial skill, else a new officer
    minted for the seat keyed by the DAY (council_engine.mint_replacement, as
    _fill_steward does). A captive holder is displaced through appoint (a
    dismissal). -> ("seated" | "minted" | "none", cid)."""
    from db import council_engine as ce
    from db import officer_missions as om
    from db import skills
    cands = ce.appoint_candidates(conn, ruler, "marshal", day=day, state=state,
                                  cap=10 ** 6).get("candidates") or []
    cands = [c for c in cands if not c.get("why_not") and not c.get("swap")]
    if cands:
        csk = skills.skills_of(conn, [c["cid"] for c in cands])
        best = max(cands, key=lambda c: (int((csk.get(c["cid"]) or {}).get(
            skills.SEAT_SKILL["marshal"], 0)), c["cid"]))
        r = ce.appoint(conn, ruler, "marshal", best["cid"], day=day, state=state)
        if r.get("ok") and _marshal_free(conn, ruler):
            return "seated", best["cid"]
    cid = ce.mint_replacement(conn, ruler, "marshal", salt=str(day), day=day)
    if cid and om.seat_holder(conn, ruler, "marshal") == cid:
        return "minted", cid
    return "none", ""


def fill_marshals(conn, state, descs, day):
    """After the commit: a ruler whose host has no free marshal (killed, never
    seated, or taken prisoner) gets one, so a lost marshal does not lock his realm
    out of drilling for good (Argon, war-ambition P2 review 10-26: the yearly
    council review replaces only a poorly-skilled sitting holder and never a
    missing one). Shares the world-wide COUNCIL_SWAPS_PER_MONTH budget's size.
    -> the seats filled."""
    made = 0
    order = sorted(descs, key=lambda x: (h01(f"ruler_ai_marshal|{x['ruler']}|{day}"), x["ruler"]))
    for x in order:
        if made >= COUNCIL_SWAPS_PER_MONTH:
            break
        ruler = x["ruler"]
        if _marshal_free(conn, ruler):
            continue                      # seated since the month's read
        if court_paused(conn, ruler):
            continue                      # retrenched and under reserve: the seat stays empty (R6)
        kind, cid = _fill_marshal(conn, state, ruler, day)
        if kind != "none":
            made += 1
        ai_log(state, day, "marshal_fill", ruler=ruler, top=x.get("top", ""),
               outcome=kind, to=cid)
    return made


def acute_reviews(conn, state, descs, day, budget):
    """The ACUTE steward review: a ruler whose realm is bankrupt, or whose
    county is rotten with graft or restless for three months, looks at his
    steward's seat NOW - bypassing the yearly slot and the worst-seat filter.
    A vacant seat is filled. Else the best candidate (never a disgraced man,
    never a councillor trading seats) replaces the steward when he beats him
    by ACUTE_SKILL_GAP stewardship points (2, not the yearly 4), through
    council_engine.appoint (a dismissal with its consequences). At most
    `budget` seats changed (the world-wide COUNCIL_SWAPS_PER_MONTH, shared with
    the yearly review); a ruler turned away for want of budget keeps no
    cooldown and looks again next month. -> the seats changed."""
    from db import council_engine as ce
    from db import officer_missions as om
    from db import skills
    swaps = tried = 0
    order = sorted(descs, key=lambda x: (h01(f"ruler_ai_acute_order|{x['ruler']}|{day}"),
                                         x["ruler"]))
    for x in order:
        ruler = x["ruler"]
        if swaps >= budget or tried >= 2 * COUNCIL_SWAPS_PER_MONTH:
            (state.get("council_review_last") or {}).pop(ruler, None)
            continue
        tried += 1
        cur = om.seat_holder(conn, ruler, "steward")
        # The STEWARD is never paused by retrenchment (Opus 10-27): retrenchment never unseats him, and a
        # broke lord whose steward died must still get one - he is the man who brings the chest back.
        if not cur:
            kind, cid = _fill_steward(conn, state, ruler, day)
            if kind != "none":
                swaps += 1
            ai_log(state, day, "acute_review", ruler=ruler, top=x.get("top", ""),
                   why=x.get("why", ""), outcome="vacant_" + kind, to=cid)
            continue
        excl = set((state.get("disgraced_stewards") or {}).get(ruler) or ())
        cands = ce.appoint_candidates(conn, ruler, "steward", day=day, state=state,
                                      cap=10 ** 6, exclude=excl).get("candidates") or []
        cands = [c for c in cands if not c.get("why_not") and not c.get("swap")]
        if not cands:
            ai_log(state, day, "acute_review", ruler=ruler, top=x.get("top", ""),
                   why=x.get("why", ""), outcome="no_candidate", out=cur)
            continue
        csk = skills.skills_of(conn, [cur] + [c["cid"] for c in cands])
        sk = skills.SEAT_SKILL["steward"]
        v = int((csk.get(cur) or {}).get(sk, 0))
        best = max(cands, key=lambda c: (int((csk.get(c["cid"]) or {}).get(sk, 0)), c["cid"]))
        bv = int((csk.get(best["cid"]) or {}).get(sk, 0))
        if bv - v < ACUTE_SKILL_GAP:
            ai_log(state, day, "acute_review", ruler=ruler, top=x.get("top", ""),
                   why=x.get("why", ""), outcome="kept", out=cur, skill=v, best=bv)
            continue
        r = ce.appoint(conn, ruler, "steward", best["cid"], day=day, state=state)
        if r.get("ok"):
            swaps += 1
        ai_log(state, day, "acute_review", ruler=ruler, top=x.get("top", ""),
               why=x.get("why", ""),
               outcome="replaced" if r.get("ok") else "failed",
               out=cur, to=best["cid"], skill=v, best=bv)
    return swaps


def npc_audits(conn, state, descs, day):
    """The yearly NPC audit: the ruler (his chancellor, else himself) goes over
    his most corrupt county's books (finance_audit.audit_npc - one keyed roll,
    stamps state["audit_last"] either way). A dishonest steward CAUGHT is put
    out through council_engine.dismiss_officer, recorded as disgraced
    (state["disgraced_stewards"][ruler], never a candidate again) and the seat
    refilled. -> the stewards replaced."""
    from db import council_engine as ce
    from db import finance_audit as fa
    from db import officer_missions as om
    made = 0
    for x in descs:
        ruler, county_tid = x["ruler"], x["county"]
        chancellor = om.seat_holder(conn, ruler, "chancellor")
        r = fa.audit_npc(conn, state, ruler, county_tid, chancellor or ruler, day)
        if not r.get("ok"):
            ai_log(state, day, "audit", ruler=ruler, county=county_tid,
                   why=x.get("why", ""), outcome=r.get("why", "none"))
            continue
        outcome, to = "cleared", ""
        if r["caught"]:
            if om.seat_holder(conn, ruler, "steward") != r["steward"]:
                outcome = "caught_gone"
            else:
                out = ce.dismiss_officer(conn, ruler, "steward", cid=r["steward"],
                                         insult=True, grace=False, day=day, state=state)
                if out.get("ok"):
                    _disgrace(state, ruler, r["steward"])
                    outcome = "dismissed"
                    kind, to = _fill_steward(conn, state, ruler, day)
                    if kind != "none":
                        made += 1
                else:
                    outcome = "caught_not_dismissed"
        ai_log(state, day, "audit", ruler=ruler, county=county_tid, why=x.get("why", ""),
               outcome=outcome, steward=r["steward"], p=round(r["p"], 2), to=to)
    return made


# ---------------------------------------------------------------------------
# AI-vs-AI priced peace (the war engine's campaign week; behind the flag)
# ---------------------------------------------------------------------------

def _baskets(conn, war, winner):
    """Every basket the winner may take, cheapest first (keyed tiebreak)."""
    from db import peace_terms as pt
    terms = pt.allowed_terms(conn, war, winner)
    ids = {t["id"] for t in terms}
    mains = [[]] + ([["main"]] if "main" in ids else []) \
        + ([["vassalage"]] if "vassalage" in ids else [])
    golds = [[]]
    for t in terms:
        if t["id"] == "gold":
            golds += [[o["id"]] for o in t["options"]]
    smalls = [[]]
    for sid in ("release_prisoners", "renounce_claim"):
        if sid in ids:
            smalls = smalls + [s + [sid] for s in smalls]
    out = []
    for m in mains:
        for g in golds:
            for s in smalls:
                b = m + g + s
                if b:
                    out.append((pt.price(b), h01(f"ai_peace_basket|{war['id']}|{sorted(b)}"), b))
    out.sort(key=lambda x: (x[0], x[1]))
    return [(pr, b) for pr, _k, b in out]


def peace_week(conn, war, day_ord, events):
    """AI-vs-AI priced peace (plan 3.3): a losing AI leader at demand <=
    AI_PEACE_DEMAND offers the cheapest basket the winner's
    peace_terms.acceptance takes, settled on the spot (two AI courts; nobody
    reads the letter). True when a peace was struck - the caller must stop
    the week. A war the player fights in (as a belligerent or an ally) is
    never touched. Off unless AI_PRICED_PEACE."""
    if not AI_PRICED_PEACE:
        return False
    try:
        return _peace_week(conn, war, day_ord, events)
    except Exception as exc:
        print(f"[ruler_ai] AI peace skipped: {exc}")
        return False


def _peace_week(conn, war, day_ord, events):
    from db import peace_terms as pt
    from db import war_engine as we
    if war.get("status") != "raging":
        return False
    if we._player_belligerent(conn, war):
        return False
    _pid, ptitles = we._player_and_titles(conn)
    allies = (we._det(war.get("detail")).get("allies") or {})
    mine = set(ptitles or [])
    if any(t in mine for side in ("attacker", "defender")
           for t in (allies.get(side) or [])):
        return False
    loser = None
    for side in ("attacker", "defender"):
        if pt.demand_for(war, side) <= AI_PEACE_DEMAND:
            loser = side
            break
    if not loser:
        return False
    winner = pt.other(loser)
    w_ruler = pt._ruler(conn, war[f"{winner}_title"])
    if not w_ruler:
        return False
    chosen = None
    for pr, basket in _baskets(conn, war, winner):
        ok, why = pt.acceptance(conn, war, winner, w_ruler, -pr, day_ord)
        if ok:
            chosen = basket
            break
        if why == "pride":
            return False          # the week's dice refused every basket alike
    if chosen is None:
        return False
    we._make_peace(conn, war, winner, day_ord, events, terms=list(chosen))
    row = we._one(conn, "MATCH (w:WarNode {id: $id}) RETURN w.status",
                  {"id": war["id"]})
    return bool(row and row[0] == "ended")


def siege_readiness_ok(conn, ctx, atk_top, def_top, goal_title, gold, strength_a):
    """Pre-war conquest gate: verify banners or war chest can face target walls."""
    from db import finance_engine as fe, war_engine as we
    if strength_a <= 0 or not goal_title:
        return False
    fstate = fe._load_state(conn)
    wall_lvl = int((fmil._book(fstate, goal_title) or {}).get("walls", 0) or 0)
    if wall_lvl <= 0:
        return True
    row = _one(conn, "MATCH (t:TitleNode {id: $t}) RETURN coalesce(t.military_strength, 0)", {"t": goal_title})
    gar = max(we.GARRISON_MIN, int((int(row[0]) if row else 0) * we.GARRISON_SHARE)) + int(fmil.garrison_bonus(fstate, goal_title, conn=conn) or 0)
    if wall_lvl >= 2:
        return bool(float(strength_a) * we.HOST_COMMIT_FRAC >= gar * (1.2 + 0.35 * wall_lvl)
                    or int(gold or 0) >= int(we.war_chest_need(strength_a) * (1.0 + 0.25 * wall_lvl)))
    return int(gold or 0) >= we.war_chest_need(strength_a)


def should_lift_siege(sg, ha, days_held, prog, atk_gold, starving, winter):
    """Mid-siege AI retreat gate: return reason string when siege should lift, else ''."""
    atk_m = float(sg.get("atk_morale", 75.0))
    if atk_m <= 15.0: return "morale"
    if starving and (int(atk_gold or 0) <= 0 or (winter and atk_m <= 35.0)): return "starving_broke"
    if int(days_held) > 45 and int(prog) < 20 and int(sg.get("days_left", sg.get("supply", 0)) or 0) > 40: return "stalled"
    return ""


def maybe_ai_faith_petition(conn, state, holder, tid, d_ord, *, zeal=None, fighting=None, threat=None, ctx=None):
    """Symmetrical AI faith petitions: pious rulers (zeal>=20 or free chaplain) invoke bless_host or peace_of_god."""
    if conn is None or not holder or not tid: return None
    rm = state.setdefault(STATE_KEY, {}).setdefault("rulers", {}).setdefault(tid, {}) if isinstance(state, dict) else {}
    if int(d_ord) - int(rm.get("faith_pet_day") or -9999) < 30: return None
    from db import dungeon as _dng, officer_missions as _om, religion as _rel, religion_catalog as _rc, religion_mechanics as _rm
    z = int(zeal) if zeal is not None else int((temperament.values_of(conn, holder) or {}).get("zeal", 0) or 0)
    chap = _om.seat_holder(conn, holder, "chaplain")
    if z < 20 and not (chap and not _dng.held(conn, chap)): return None
    if fighting is True or (fighting is None):
        r = _rm.petition(conn, holder, "bless_host", via_letter=True)
        if r.get("ok"):
            rm["faith_pet_day"] = int(d_ord)
            if isinstance(state, dict): ai_log(state, d_ord, "bless_host", ruler=holder, top=tid, host=r.get("host", ""))
            return {"kind": "bless_host", **r}
    th = bool(threat) if threat is not None else sensed_threat(state, tid, d_ord)
    if th and _rm.petition_why_not(conn, holder, "peace_of_god", require_clergy_near=False) is None:
        from db import alliances as _al, realm_knowledge as _rk, war_engine as _we
        my_rid = _rc.resolve_id(_rel.religion_of(conn, holder)[0] or "rel_catholic")
        ctx = ctx() if callable(ctx) else (ctx or _we.WarContext(conn, int(d_ord)))
        my_str = max(1, ctx.strength(tid))
        my_sub = set(ctx.members(tid))
        cands = [e.get("attacker_top") for e in _rk.intents_against(conn, holder, tid, int(d_ord)) if e.get("attacker_top")]
        if not cands:
            cands = [ot for ot in sorted(ctx._title)
                     if ot != tid and ot not in my_sub and not ctx.is_demesne(ot)
                     and (r_ot := ctx.ruler_of(ot)) and r_ot != holder
                     and tid not in ctx.members(ot) and ctx.strength(ot) >= my_str
                     and not _al.allied(conn, tid, ot) and ctx.border_pair(tid, ot)]
        if any(ot != tid and ctx.strength(ot) >= my_str
               and _rc.resolve_id(ctx.faith_of(ot) or (_rel.religion_of(conn, ctx.ruler_of(ot))[0] if ctx.ruler_of(ot) else "") or "") == my_rid
               for ot in cands):
            r = _rm.petition(conn, holder, "peace_of_god", via_letter=True)
            if r.get("ok"):
                rm["faith_pet_day"] = int(d_ord)
                if isinstance(state, dict): ai_log(state, d_ord, "peace_of_god", ruler=holder, top=tid)
                return {"kind": "peace_of_god", **r}
    return None
