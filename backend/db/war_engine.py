"""
war_engine.py — the strategic war ledger (war epic, M0/M1).

Doctrine (the house rules, applied to war):

  * TWO ALTITUDES, ONE TRUTH. This ledger is always right; everything the
    player sees (news lines, hosts, siege camps, vignettes) is a projection
    of it and never feeds back into it.
  * BANNERS, NOT BODIES. Armies are abstract counts drawn from
    TitleNode.military_strength. Only named souls ever die by name, and
    every one of those routes through death_engine.kill (M3+).
  * DETERMINISM. No wall clock, no RNG streams — every roll is
    h01("purpose|ids|day"). The cursor replays EVERY missed day
    unconditionally: no staleness window, no clamp (the drama engine's
    STALE_AFTER_DAYS bug class is explicitly not reproduced here). N daily
    ticks must equal one N-day jump; war_probe asserts it.
  * LOW WRITES. Kuzu dislikes long heavy-write sessions. Quiet days write
    nothing; a declaration/battle/peace writes a handful of rows keyed on
    deterministic ids (check-before-create — replays converge).
  * WAR TRAVELS BY POST. A declaration is legal when the instrument is
    DELIVERED, not when it is sealed. In M1 (Tier-B, NPC-vs-NPC) the herald
    is simulated as a keyed 1-3 day fuse; when a war touches the player
    (M5) the instrument becomes a real sealed ltr_ item carried by a real
    herald train, applied through the same _instrument_effect gate.

Milestone ownership:
  M0 — schema, cursor skeleton, wiring, read API
  M1 — NPC declarations, Tier-B weekly campaigns, war score, peace terms,
       truces, succession claims, the religion_state["holy_war"] slot,
       matured war news to the player's journal
  M2+ — muster/banner deduction, hosts as journeys, sieges, player part
"""
import json
import math
import zlib
from datetime import date as _date_cls

from db import pass_memo
from db import war_catalog
from db import death_engine as de
from db import purse

# ---------------------------------------------------------------------------
# Knobs (plan: cached-crunching-gosling.md) — FINAL as of M11, 2026-07-11:
# every value below held through the full probe (sections A-Z) plus the
# 12-year pacing soak; the one M11 tuning due was raid base_p (halved in
# war_catalog — the M2a taste note, 2-3 wars/yr).
# ---------------------------------------------------------------------------

MAX_CONCURRENT_WARS = 4
MAX_CONCURRENT_PRIVATE_WARS = 1
INDEP_HOSTILE_OP = -30
PREEMPT_MULT = 2.0
# The BASE strength ratio (attacker / defender) below which an AI ruler will not
# declare. Each ruler's own threshold spreads around it by temperament and
# soldiering (war_appetite): 0.55 for the boldest, 1.2 for the most cautious.
MIN_STRENGTH_RATIO = 0.8
APPETITE_FLOOR_RATIO = 0.55       # nobody declares below this (defender <= ~1.8x)
APPETITE_CAP_RATIO = 1.2
COUNSEL_EVEN_RATIO = 0.8          # the marshal's "an even match" line (counsel_for)
EVAL_PERIOD_DAYS = 7              # weekly, staggered by crc32(realm) % 7
HERALD_DAYS_MAX = 3               # declaration fuse: 1..3 keyed days
WAR_CHEST_UPKEEP = 10.0           # pence per 100 banners per day (M2 charges it)
WAR_CHEST_DAYS = 60               # must afford this much projected upkeep
HOST_COMMIT_FRAC = 0.70           # projected host share of realm strength
SCORE_CAP = 100
SCORE_CAPITULATE = 60             # |score| that ends the war outright
WAR_FATIGUE_DAYS = 540            # after this, a near-drawn war goes white
FATIGUE_WHITE_MAX_SCORE = 36      # "near-drawn": |score| under this = demand 60 (priced peace)
UPKEEP_FLOOR = 0                  # a week's bread never refunds a negative treasury
DRIFT_PERIOD_DAYS = 30            # score decays 1 toward 0 on this period
BATTLE_STEP_MIN = 4               # a campaign swing this big is "a battle"
NEWS_FAR_MIN = 3 * 1440           # war news matures like far death news
NEWS_LOOKBACK_DAYS = 45
CLAIM_YEARS = 10                  # a passed-over heir nurses it this long
FERVOR_HOLY_WIN = -25             # winner's faith is spent by victory
FERVOR_HOLY_LOSE = -15
FERVOR_HOLY_VICTIM = +10          # the attacked faith hardens

# --- M2a: muster & coin ----------------------------------------------------
MUSTER_DAYS_ATK = 21              # banners gather from declaration day
MUSTER_DAYS_DEF = 14              # the defended muster faster
COMMIT_FULL = 0.70                # a willing vassal's share of his strength
COMMIT_HALF = 0.35                # a grudging one's
COMMIT_ALLY = 0.5                 # an ally sends half of his realm's banners (3.2, Argon F7)
FALLEN_DEAD_SHARE = 1.0 / 3.0     # of the banners a host lost, the share that died; the rest
                                  # (wounded, freed, deserted) go home at the peace (_make_peace)
MUSTER_BASE_P = 60.0              # + opinion/2 (±25) + fear/4; distance @ M4
LOYAL_VASSAL_DEFENSE_BONUS = 20.0       # loyal non-plotting vassals rally when a rebel attacks their solvent liege
LOYAL_VASSAL_DEFENSE_WARM_BONUS = 25.0  # ...even more reliably when opinion >= 15
LOYAL_VASSAL_DEFENSE_MIN_OP = -10       # vassals who dislike their liege get no defense rally bonus
_USURPATION_WAR_KINDS = frozenset({"depose", "claim", "rebellion", "independence"})
_USURPATION_WAR_CBS = frozenset({"cb_claim", "cb_independence", "cb_depose", "cb_rebellion", "cb_succession"})
_SECOND_FRONT_CBS = frozenset({"cb_claim", "cb_independence", "cb_depose"})
EXCOMM_MUSTER_PENALTY = -20.0
# Severe battle morale penalty (edge points) when monthly wages have been missed (0, 1, 2, 3+ months).
UNPAID_MORALE_PENALTY = (0.0, -2.5, -5.0, -7.5)
UNPAID_DESERT_RATE = (0.0, 0.05, 0.10, 0.15)  # weekly live-banner desertion share at 0/1/2/3+ missed wage months
ENEMY_TERRITORY_UPKEEP_MULT = 0.5             # hosts campaigning in enemy counties still pay 50% upkeep


def unpaid_morale_penalty(conn, title_id, *, fin_state=None):
    """Battle morale penalty (edge points <= 0) for an army whose lord has missed monthly wages."""
    if not title_id:
        return 0.0
    from db import manpower as _mp_m
    missed = _mp_m.missed_wage_months(conn, title_id, fin_state=fin_state)
    return float(UNPAID_MORALE_PENALTY[min(missed, len(UNPAID_MORALE_PENALTY) - 1)])


def _bm_refuses_muster(conn, cid, day_ord=None):
    if not cid: return False
    try:
        from db import blackmail as _bm
        fn = getattr(_bm, "refuses_muster", None)
        if not callable(fn): return False
        try: return bool(fn(conn, cid, day_ord=day_ord))
        except TypeError: return bool(fn(conn, cid))
    except Exception: return False


def _char_faith(conn, cid):
    row = _one(conn, "MATCH (c:Character {id: $c})-[:FOLLOWS_RELIGION]->(r:ReligionNode) RETURN r.id ORDER BY r.id LIMIT 1", {"c": cid}) if cid else None
    return row[0] if row and row[0] else None


def _excomm_muster_penalty(conn, ctx, top, top_ruler, v_tid, v_ruler):
    if not ctx.ruler_excommunicated(top): return 0.0
    vf, lf = _char_faith(conn, v_ruler) or ctx.faith_of(v_tid), _char_faith(conn, top_ruler) or ctx.faith_of(top)
    return EXCOMM_MUSTER_PENALTY if (vf and lf and vf == lf) else 0.0


def _vulnerable_for_second_front(conn, target_top, *, wars=None, fin_state=None):
    """True ONLY when `target_top` is in exactly 1 active war AND (losing by score <= -25 OR missed_wage_months >= 2)."""
    if not target_top: return False
    in_w = [(w, "attacker" if target_top in side_tops(w, "attacker") else "defender")
            for w in (active_wars(conn) if wars is None else wars)
            if w.get("status") in ("herald", "raging")
            and (target_top in side_tops(w, "attacker") or target_top in side_tops(w, "defender"))]
    if len(in_w) != 1: return False
    w, side = in_w[0]
    sc = int(w.get("score") or 0)
    if (sc if side == "attacker" else -sc) <= -25: return True
    try:
        from db import manpower as _mp_sf
        return int(_mp_sf.missed_wage_months(conn, target_top, fin_state=fin_state) or 0) >= 2
    except Exception: return False


def _can_second_front(conn, ctx, def_top, busy, wars, fin_state=None):
    v_tgt = def_top if def_top in busy else ctx.realm_top(def_top)
    return not (def_top != v_tgt and def_top in busy) and _vulnerable_for_second_front(conn, v_tgt, wars=wars, fin_state=fin_state)


def _vassal_defense_bonus(conn, war, det_war, side, top_title, op):
    """Extra muster turnout for loyal non-plotting vassals defending a liege against a
    rebellious vassal / usurpation war. Erodes when monthly wages have been missed
    (full at 0 missed months, halved at 1, gone at 2+) and never aids disgruntled vassals."""
    if side != "defender":
        return 0.0
    w_cb = str((war or {}).get("cb") or "").strip().lower()
    w_kind = str((war or {}).get("kind") or "").strip().lower()
    if not ((det_war or {}).get("private") or w_cb in _USURPATION_WAR_CBS or w_kind in _USURPATION_WAR_KINDS):
        return 0.0
    if float(op or 0.0) < LOYAL_VASSAL_DEFENSE_MIN_OP:
        return 0.0
    missed = 0
    if conn is not None and top_title:
        from db import manpower as _mp_m
        missed = _mp_m.missed_wage_months(conn, top_title)
    if missed >= 2:
        return 0.0
    base = LOYAL_VASSAL_DEFENSE_WARM_BONUS if float(op or 0.0) >= 15.0 else LOYAL_VASSAL_DEFENSE_BONUS
    return base * 0.5 if missed == 1 else base
REPLENISH_RATE = 0.01             # weekly, of the deficit toward the cap
REPLENISH_WEEKDAY = 3             # day_ord % 7 == 3
TIERB_CAS_LOSER = (0.06, 0.010, 0.20)    # base, per-|step|, cap — of banners
TIERB_CAS_WINNER = (0.02, 0.005, 0.10)
BROKE_SCORE_PRESSURE = 2          # an unpaid host bleeds score every week
BROKE_FATIGUE_DAYS = 180          # a broke, drawn war goes white early
LEVY_PER_FORT = (2, 4)            # token souls per contributing seat (M2b)
LEVY_HOST_CAP = 12                # per host; ~24 real souls per war, capped
LEVY_ROLES = ("guard", "huntsman", "groom")

# --- M3: named fates. Rates are PER BATTLE-WEEK and low — a ~10-battle war
# costs a knight ~14% cumulative. Rulers never die in Tier-B abstraction
# (their fates wait for Tier-A battles the player can witness, M6).
# --- M4-lite: hosts on the march (Tier-A wars touch the player's realm) --
ARMY_SPEED_FACTOR = 2.0           # minutes multiplier vs a noble train
ATTRITION_MARCH = 0.005           # of banners, per marching day
MARCH_FALLBACK_DAYS = 7           # ledger ETA when no route engine (headless)

# --- M5: the summons — the player's banners wait for HIS answer ----------
SCUTAGE_MULT = 2.0                # twice the war-chest cost of your banners
REFUSE_OPINION = -20              # the liege remembers an open refusal
SILENT_OPINION = -10              # and remembers silence, a little less
ANSWER_KINDS = ("answer_call", "send_banners", "beg_off", "refuse")

KNIGHT_ROLES = ("household_knight",)
KNIGHTS_HOST_CAP = 6
FATE_KNIGHT_DEAD = 0.015
FATE_KNIGHT_CAPTURED = 0.03
FATE_LEVY_DEAD = 0.02
FATE_WINNER_DEAD = 0.005
RANSOM_KNIGHT = 2400              # £10; captor pockets half at the peace
KNIGHT_GROWTH_BLOODED_P = 1.0 / 2.0   # 1 in 2 on a knight's first battle ("blooded")
KNIGHT_GROWTH_WON_P = 1.0 / 3.0       # 1 in 3 on a later battle won
KNIGHT_GROWTH_LOST_P = 1.0 / 5.0      # 1 in 5 on a later battle lost
KNIGHT_OLD_WOUND_P = 1.0 / 20.0       # 1 in 20 surviving knights on a lost battle

# --- M6: Battle Model v2 — three keyed phases (charge / press / break)
# decide every field, NPC-vs-NPC included. Numbers stay king (the banner
# ratio keeps its old weight); training, knights, and the commander's
# martial hand tilt the EDGE; morale rides recorded facts (an oration, a
# blessed host, the player standing in the line). Bonuses can never swamp
# numbers: |edge| <= EDGE_CLAMP against power's +/-8. The summed margins
# map back into today's step envelope, so the battle gate, score, peace,
# and casualty contracts hold verbatim.
PHASE_DICE = 4.5                  # per-phase luck scale (3-phase SD ~3.2)
STEP_CLAMP = 13                   # |step| cap pre-broke — today's exact range
MARTIAL_DIV = 6.0                 # commander martial 0-20 -> 0-3.33 edge pts
KNIGHT_PTS = 0.25                 # per knight riding, counted to 6
KNIGHT_BAND_PTS = {
    "hopeless": 0.10,
    "green": 0.15,
    "seasoned": 0.25,
    "veteran": 0.35,
    "master": 0.45,
}
QUALITY_PER_TIER = 0.75           # per banner-weighted avg tier above Count
QUALITY_CAP = 2.0
DEFENDER_GROUND = 0.75            # the defender knows the field
EDGE_CLAMP = 4.0
MORALE_CLAMP = 4.5                # unpaid/supply morale shock sits outside tactical EDGE_CLAMP
ROUT_MARGIN = 6.0                 # |m1+m2| this big ends it early
PURSUIT_PTS = 2.0                 # phase 3 becomes the pursuit, diceless
ROUT_CAS_LOSER = 0.03             # the pursuit is where fields turn cruel
ROUT_CAS_WINNER = -0.01
ORATION_PTS = {"success": 1.5, "partial_success": 0.75,
               "partial_failure": 0.0, "full_failure": -0.5}
STATION_PTS = {"line": 0.5, "reserve": 0.0, "hang_back": -0.5}
BLESSED_PTS = 0.5                 # bless_host petition (recorded on the host)
PRESENT_PTS = 0.5                 # the count stands with them (recorded fact)
FATE_CMD_DEAD = 0.01              # knight-commanders only; rulers stay exempt
FATE_CMD_CAPTURED = 0.04
MARSHAL_MUSTER_CLAMP = (-4.0, 6.0)   # (martial-8)/2 onto every respond_p
# Realm Statecraft 1.4: a week fights a FIELD only when the hosts are in
# CONTACT (a ledger predicate: host_orders / in_contact). Before contact, a
# week in the DEFAULT posture (the attacker advancing on the prize, both sides
# seeking battle) is a SKIRMISH: the same keyed dice, the step scaled by this.
# Measured 2026-10-13 on the decade: 5 of 185 campaign weeks fell before
# contact (one per war, the first week after the attacker's muster). Swept
# 0.0 / 0.5 / 0.75 / 0.8 / 0.9 / 1.0: every value keeps the decade gate, but
# at 0.8 and below the decade's one fatigue white peace (544 days, four past
# the line) tips into a defender capitulation at 551 — 0.9 is the largest cut
# that leaves the mean days and the end-kind shares exactly as before.
SKIRMISH_STEP_MULT = 0.9
MARTIAL_MIN, MARTIAL_MAX = 0, 20

# --- M7: the siege ledger. The host that reaches the goal sits down before
# its walls. The works are DERIVED closed-form from keyed dice (a quiet
# siege day computes and writes NOTHING — the Kuzu low-write doctrine);
# only events touch the graph: the investment, a failed storm, a relieving
# field, the fall. Occupation is a pure OVERLAY edge — HOLDS_TITLE and both
# vassalage edges never move, so succession cannot even see it (the probe
# kills the occupied holder mid-siege to prove it). HostNode.siege_progress
# stays 0 by design: the M0 column is superseded by derivation.
SIEGE_SUPPLY_BASE = 90            # the larder: days from investment
SIEGE_SUPPLY_PER_TIER = 10        # grander seats hold longer
SIEGE_MIN_DAYS = 10               # minimum larder days when backed by a barn
SIEGE_MAX_DAYS = 240              # maximum larder days when backed by a barn
SIEGE_SURGE_P = 0.25              # keyed daily chance the works gain +2
SIEGE_FALL_PROGRESS = 100
SIEGE_SORTIE_P = 0.15             # weekly; the garrison undoes some works
SIEGE_SORTIE_SETBACK = 4          # + garrison/DIV more per sortie
SIEGE_SORTIE_GARRISON_DIV = 400
SIEGE_ASSAULT_MIN = 55            # NPC attackers try ladders past this
SIEGE_ASSAULT_P = 0.25            # weekly appetite once eligible
SIEGE_BREACH_BASE = 0.10
SIEGE_BREACH_PER_PROGRESS = 0.008 # per point of works beyond the minimum
SIEGE_BREACH_CAP = 0.60
GATE_OPENED_BREACH = 0.25          # C8 (user c8.1): a traitor's unbarred gate adds this to the outer-wall breach
MUSTER_PLOT_OPINION = -15          # C8: the liege's regard for a vassal who withholds his banners for a plot
SIEGE_ASSAULT_CAS = 0.04          # of besieger banners, scaled by the walls
SIEGE_ASSAULT_TEACH = 3           # a failed storm still teaches the works
SIEGE_RELIEF_SETBACK_MULT = 2     # a true defender field win: 2x|step| undone
SCORE_GOAL_FALLEN = 30            # the epic's number, once, at the fall
GARRISON_SHARE = 0.5              # of the goal county's residue strength
GARRISON_MIN = 50
# P11 (R12, D15; PLAN_D P): a castle joined to or inside a WALLED town is reached through the town. sg['stage']
# 'town' then 'castle' (missing = 'castle': every legacy siege is one stage); sg['target_loc'] stays the FORT
# throughout (every reader keys on it); each stage restarts the closed-form clock on its own invest_day.
TOWN_WALL_LEVEL = 1               # a town wall counts as one level of walls (supply days, storm losses)
TOWN_WATCH_MIN = 15               # the town watch that helps the castle garrison hold the town wall ...
TOWN_WATCH_PER_SOUL = 0.25        # ... or this share of the town's own living residents, the greater
TOWN_FALL_LOSS = {"storm": 0.15, "betrayal": 0.15, "works": 0.05, "hunger": 0.0}   # of the castle men, falling back
OUTER_GATE_PACE_MULT = 0.5        # the joined castle's country gate: the works go slower ...
OUTER_GATE_BREACH_MULT = 0.75     # ... a storm breaches less often ...
OUTER_GATE_WALLS_ADD = 0.5        # ... and costs the stormers more (the user 11-14: "the harder way")

# --- M8: the leaguer — the siege the player STANDS IN (his own county the
# goal). Same ledger, harder clock: the epic paces player-facing sieges at
# 12-20 days, so the works run at a multiple and the larder is short. His
# preparations are recorded facts on the war detail (leaguer_prep), read
# by the invest and by the edges — never presence.
SIEGE_PLAYER_PACE = 1.0           # Epic F1-B: removed 5x player warp; works pace by walls & ratio
SIEGE_PLAYER_SUPPLY = 16          # days of larder unprepared (unseeded fallback only)
PROVISIONS_SUPPLY_DAYS = 6        # "lay in provisions" buys this much
PROVISIONS_COST = 960             # £4 from the county chest, pence
LEVY_IN_GARRISON_MULT = 1.5       # "call the levy inside"
RELIEF_RIDER_TAKEN_P = 0.25       # the rider for relief, on a closed road
RELIEF_EDGE = 1.0                 # the liege's weight, once he knows
DEFIED_ASSAULT_MULT = 2.0         # defiance at the walls whets ladders
# Epic F1-B: causal sieges, live drain, 3-tier rationing, dual morale & feudal service escalation
BREACH_THRESHOLD = 75
BREACH_STORM_BONUS = 0.25
BREACH_STORM_CAP = 0.85
FEUDAL_SERVICE_DAYS = 40
FEUDAL_OVERDUE_MULT = 1.5
RATION_BURN = {"full": 1.0, "half": 0.65, "scraping": 0.35}
RATION_MORALE_DAILY = {"full": 0.0, "half": -0.5, "scraping": -1.5}
ALE_PER_MOUTH_DAY = 0.03
SIEGE_EVENT_P = 0.12
SIEGE_EVENT_COOLDOWN = 3
WALL_PACE_MULT = {0: 1.35, 1: 1.0, 2: 0.65, 3: 0.45}
SIEGE_MINI_EVENTS = (
    ("night_camp_raid", -6.0, 4.0, 4, 0.0, 0.0, False, "Defenders slipped out by dark and fired a corner of the siege camp."),
    ("camp_flux", -7.0, 0.0, 0, 0.02, 0.0, False, "The bloody flux has taken hold in the besiegers' ditches."),
    ("engine_fire", -4.0, 2.0, 6, 0.0, 0.0, False, "Pitch from the walls caught a siege engine and burned it to the axle."),
    ("mine_collapse", -5.0, 2.0, 5, 0.01, 0.0, False, "A sapper gallery caved in beneath the ditch, burying its timbers."),
    ("foul_well", 0.0, -7.0, 0, 0.0, 0.0, False, "The castle well turned sour; men inside drink sparingly and murmur."),
    ("deserters_ditch", 2.0, -6.0, 0, 0.0, 0.03, False, "Sentries slipped over the wall by rope in the small hours."),
    ("forage_ambush", -6.0, 2.0, 0, 0.0, 0.0, True, "Foragers from the siege camp were ambushed and lost their wagons."),
    ("belfry_burn", -5.0, 5.0, 5, 0.0, 0.0, False, "Flaming arrows set the besiegers' timber tower ablaze before the wall."),
)

# --- M9: crowns & chains — the player's own statecraft. His declarations
# run the SAME gates the NPC evaluators face (chest, strength, truce,
# busy); peace is sued at a keyed ear; ransoms move real gold with the
# crown's third; magnanimity buys regard.
SUE_COOLDOWN_DAYS = 14            # a refused ear stays cold this long
SUE_ACCEPT_SCORE = 20             # they hear terms unless clearly winning
SET_FREE_OPINION = 10             # their ruler remembers the grace
RANSOM_DEMAND_STAGGER = 7         # kin answer on their own week

# --- M10: the church's word on the sword.
HOLY_CALL_MULT = 5.0              # a called holy war whets the appetite
HOLY_CALL_DAYS = 90               # matching religion_mechanics' season
HOLY_WAR_GRACE_DAYS = 7           # Day 1..7 opening grace (0% cb_holy_war)
HOLY_WAR_RAMP_END_DAY = 30        # Day 8..30 linear ramp 0.15 -> 1.0
HOLY_WAR_RAMP_START = 0.15
VETERANS_TALE_DAYS = 180          # the tale is fresh this long after peace
VETERANS_TALE_CHANCE = 0.10


def holy_war_stagger(day_ord, start_ord=None):
    """Day 1-30 opening stagger for cb_holy_war: 0% Days 1-7, linear 0.15->1.0 across Days 8-30."""
    if start_ord is None:
        from db.world_start import START_DATE
        start_ord = START_DATE.toordinal()
    day_num = int(day_ord) - int(start_ord) + 1
    if day_num < 1 or day_num >= HOLY_WAR_RAMP_END_DAY:
        return 1.0
    if day_num <= HOLY_WAR_GRACE_DAYS:
        return 0.0
    span = HOLY_WAR_RAMP_END_DAY - (HOLY_WAR_GRACE_DAYS + 1)
    t = (day_num - (HOLY_WAR_GRACE_DAYS + 1)) / float(span)
    return HOLY_WAR_RAMP_START + (1.0 - HOLY_WAR_RAMP_START) * t

# --- world-titles wave 3 (R1): a border raid is a RAID. A war stamped a raid
# at its declaration (detail.raid, see _declare_war) musters a raiding PARTY,
# not a realm: the attacker's OWN titles (his demesne, never a vassal's or an
# ally's banners) send RAID_SHARE of their men; the defender answers with his
# own titles and the raided county's men at the same share. The party rides in
# (no siege, no occupation), fights whoever comes up while it is in the county,
# and goes home after RAID_DAYS: the score then says who had the better of it.
# 5-year sim s15 r5 (logs/econ2/demography_sink.md): 31 of 53 wars were raids
# fought as full musters and sieges, ~4k war dead a year.
RAID_SHARE = 0.10                 # of a contributing title's men who ride (a few score: ~50 from a county)
RAID_MUSTER_DAYS_ATK = 7          # riders saddle in a week, not three
RAID_MUSTER_DAYS_DEF = 3          # the raided county answers in days
RAID_RIDE_DAYS = 3                # Tier B: the ledger ride into the raided county
RAID_DAYS = (35, 56)              # keyed: declaration to the ride home, five to eight weeks
RAID_PLUNDER_STEP = 3             # a week in the county nobody contests: the countryside is theirs
RAID_CARRY_D = 12                 # pence of coin and goods a surviving rider carries home
RAID_CARRY_SACKS = 2              # grain sacks a surviving rider drives or carries home

# --- world-titles wave 3 (R7, user 10-28): a war wants a GRIEVANCE. The weekly
# declaration odds scale with what the declaring ruler feels for the target's
# ruler: a liked neighbour is never attacked, indifference halves the appetite,
# dislike restores it and hatred whets it (grievance_factor); his ESTEEM of the
# man (contempt for his deeds whets, regard cools) and his FEAR of him (slower
# to strike at a man he fears) multiply on top. Rivals keep their own weight.
GRIEVANCE_LIKED_OP = 20           # opinion at and above which he will not declare
GRIEVANCE_INDIFFERENT = 0.5       # the factor at opinion 0
GRIEVANCE_DISLIKE_OP = -20        # ... 1.0 here
GRIEVANCE_HATE_OP = -60           # ... GRIEVANCE_HATE_MAX here and below
GRIEVANCE_HATE_MAX = 1.5
GRIEVANCE_HOLY_CALLED = 0.25      # a holy war his church calls, upon a liked ruler
GRIEVANCE_RIVAL_FLOOR = 1.0       # a rivalry is a grievance of its own
ESTEEM_CONTEMPT_MAX = 1.25        # esteem -100 (contempt for his deeds)
ESTEEM_REGARD_MIN = 0.6           # esteem +100 (regard for them)
FEAR_DETER_MIN = 0.5              # fear 100: half as quick to strike at the man he fears
WARD_HOSTAGE_DETER, WARD_HOSTAGE_DETER_CRUEL, WARD_HOSTAGE_DETER_LOVING = 0.10, 0.30, 0.05

# ---------------------------------------------------------------------------
# Schema (lazy, idempotent — the death_engine._ALTERS pattern)
# ---------------------------------------------------------------------------

_ALTERS = [
    "ALTER TABLE GameState ADD war_state STRING DEFAULT ''",
    # M6: the one personal combat stat. Lazily materialized per soul by
    # martial_of on first ask (no bulk backfill — Kuzu dislikes long
    # heavy-write sessions); -1 is the unset sentinel, 0 a legal value.
    "ALTER TABLE Character ADD martial INT64 DEFAULT -1",
    # Military options: a PRIVATE war is one a vassal wages inside his own
    # realm (count against count, or a vassal against his liege for
    # independence). The liege sits it out, no kingdom border closes, the
    # belligerent musters his own county at the ordinary share. Runs after the
    # CREATE on old worlds; the CREATE below already declares it for new ones.
    "ALTER TABLE WarNode ADD private BOOLEAN DEFAULT false",
]

_NODE_CREATES = [
    "CREATE NODE TABLE WarNode (id STRING, cb STRING, attacker_title STRING, "
    "defender_title STRING, goal_title STRING, claimant_cid STRING, "
    "started_day INT64, ended_day INT64, status STRING, outcome STRING, "
    "score INT64, tier STRING, holy BOOLEAN, detail STRING, "
    "private BOOLEAN DEFAULT false, PRIMARY KEY (id))",
    # Hosts stay empty until M2 (muster); the table exists from first boot so
    # every later milestone is a data change, not a schema change.
    "CREATE NODE TABLE HostNode (id STRING, war_id STRING, owner_title STRING, "
    "side STRING, banners INT64, knights STRING, levy STRING, "
    "commander_cid STRING, contributions STRING, state STRING, loc_id STRING, "
    "target_loc STRING, journey_trip STRING, siege_progress INT64, "
    "siege_supply INT64, garrison INT64, created_day INT64, detail STRING, "
    "PRIMARY KEY (id))",
]

_REL_CREATES = [
    # Occupation is a war OVERLAY: HOLDS_TITLE and both vassalage edges are
    # untouched, so resolve_succession cannot even see it. Unused until M7.
    "CREATE REL TABLE OCCUPIED_BY (FROM TitleNode TO TitleNode, "
    "war_id STRING, since_day INT64)",
    "CREATE REL TABLE TRUCE_WITH (FROM TitleNode TO TitleNode, "
    "until_day INT64, war_id STRING)",
    "CREATE REL TABLE CLAIM_ON (FROM Character TO TitleNode, "
    "kind STRING, since_day INT64, expires_day INT64)",
    "CREATE REL TABLE PRISONER_OF (FROM Character TO TitleNode, "
    "war_id STRING, since_day INT64, ransom INT64)",
]

_configured = {"done": False}


def configure(conn):
    if not conn.__dict__.get("_sov_ddl_war_engine"):
        ensure_schema(conn)
    if not conn.__dict__.get("_sov_war_player_strength_synced"):
        conn.__dict__["_sov_war_player_strength_synced"] = True
        _sync_player_top_strength(conn)
    _configured["done"] = True


def _sync_player_top_strength(conn):
    """Sync the player's top title `TitleNode.military_strength` and `mil_cap`
    with his household knights (Knights P3, knights.md:118) when configuring a
    connection on a world whose people are already counted, so a save loaded
    past the revision-7 people_and_caps migration does not hold a pre-knights
    strength facade until the next weekly `_manpower_week` sweep."""
    try:
        from db import knights as _kn, manpower
        mst = manpower.load_state(conn)
        counties = mst.get("counties") or {}
        if not counties:
            return
        try:
            _kn.migrate_player(conn)
        except Exception:
            pass
        p_top, p_cids, _ = manpower._player_top_knight_cids(
            conn, include_riding=True)
        if not p_top or not p_cids:
            return
        men = _company_men_by_title(conn) or {}
        away = manpower.away_banners(conn)
        s = manpower.sync_strength(
            conn, mst, p_top,
            company_men=int(men.get(p_top) or 0),
            away=away,
        )
        ws = _load_state(conn)
        caps = ws.get("mil_cap") if isinstance(ws, dict) else None
        if isinstance(caps, dict):
            trow = _one(conn, "MATCH (t:TitleNode {id: $t}) RETURN t.tier "
                              "ORDER BY t.id LIMIT 1", {"t": p_top})
            tier = (trow[0] if trow and trow[0] else None) or "Count"
            cap_val = None
            if tier == "Count":
                cid = manpower.county_of_title(conn, p_top)
                people = counties.get(cid) if cid else None
                if people:
                    cap_val = int(round(
                        people["cap"] * people["target"]["arms"] / 100.0
                    )) + manpower.knight_banners_of(conn, p_cids)
                    if s is not None and s > cap_val:
                        cap_val = int(s)
            elif tier in manpower.REALM_TIERS:
                cap_val = int(manpower.household_strength(
                    conn, mst, p_top, tier,
                    companies=int(men.get(p_top) or 0),
                    knights=p_cids,
                ))
            if cap_val is not None and caps.get(p_top) != cap_val:
                caps[p_top] = cap_val
                _save_state(conn, ws)
    except Exception:
        pass


def ensure_schema(conn):
    if conn.__dict__.get("_sov_ddl_war_engine"):
        return
    for stmt in _ALTERS + _NODE_CREATES + _REL_CREATES:
        try:
            conn.execute(stmt)
        except Exception:
            pass  # already there
    conn.__dict__["_sov_ddl_war_engine"] = True


# ---------------------------------------------------------------------------
# Small helpers (the one-per-module h01 discipline)
# ---------------------------------------------------------------------------

def _rows(conn, query, params=None):
    res = conn.execute(query, params or {})
    out = []
    while res.has_next():
        out.append(res.get_next())
    return out


def _one(conn, query, params=None):
    r = _rows(conn, query, params)
    return r[0] if r else None


def h01(key):
    return (zlib.crc32(key.encode()) % 100_000) / 100_000.0


def _load_state(conn):
    row = _one(conn, "MATCH (g:GameState) RETURN g.war_state")
    if not row or not row[0]:
        return {}
    try:
        return json.loads(row[0])
    except Exception:
        return {}


def _save_state(conn, state):
    conn.execute("MATCH (g:GameState) SET g.war_state = $s",
                 {"s": json.dumps(state)})


def _det(war_row_detail):
    try:
        return json.loads(war_row_detail) if war_row_detail else {}
    except Exception:
        return {}


def _is_raid(war):
    """Was this war sealed as a RAID (world-titles R1; _declare_war)?"""
    return bool(war) and bool(_det(war.get("detail")).get("raid"))


def raid_end_day(war):
    """The day a raid's riders turn for home (fixed at the sealing)."""
    det = _det(war.get("detail"))
    return int(det.get("raid_end_day") or (int(war.get("started_day") or 0) + RAID_DAYS[1]))


# ---------------------------------------------------------------------------
# WarContext — one evaluation day's cached view of the political graph,
# BULK-LOADED at construction (~8 queries total) with realm structure
# computed in Python. Per-top lazy queries were the daily pass's whole
# cost (~60/day); same values, same rolls, identical outcomes — cheaper.
# Predicates in war_catalog read the world only through this.
# ---------------------------------------------------------------------------

# WarContext's structural maps, each memoised alone for a daily pass (db/pass_memo.py): a context
# is built many times a pass and these four change only by a write that names their edge type.
# Flat {str: str} dicts, so the memo hands each caller its own copy.
@pass_memo.snapshot("war.borders", r"BORDERS")
def _borders_all(conn):
    out = {}
    for x, y in _rows(conn, "MATCH (x:LocationNode)-[:BORDERS]-(y:LocationNode) RETURN x.id, y.id"):
        if x and y:
            out.setdefault(x, set()).add(y)
    return {k: frozenset(v) for k, v in out.items()}


@pass_memo.memo("war.liege", r"DE_FACTO_VASSAL_OF")
def _liege_map(conn):
    return {r[0]: r[1] for r in _rows(
        conn, "MATCH (a:TitleNode)-[:DE_FACTO_VASSAL_OF]->(b:TitleNode) "
              "RETURN a.id, b.id")}


@pass_memo.memo("war.dj_liege", r"DE_JURE_VASSAL_OF")
def _dj_liege_map(conn):
    out = {}
    for a, b in _rows(conn, "MATCH (a:TitleNode)-[:DE_JURE_VASSAL_OF]->"
                            "(b:TitleNode) RETURN a.id, b.id"):
        out[a] = b
    return out


@pass_memo.memo("war.county_loc", r"CAPITAL_LOCATION|\btier\b")
def _county_loc_map(conn):
    return {r[0]: r[1] for r in _rows(
        conn, "MATCH (t:TitleNode)-[:CAPITAL_LOCATION]->(l:LocationNode) "
              "WHERE t.tier = 'Count' RETURN t.id, l.id")}


@pass_memo.memo("war.faith", r"STATE_RELIGION")
def _faith_map(conn):
    return {r[0]: r[1] for r in _rows(
        conn, "MATCH (t:TitleNode)-[:STATE_RELIGION]->(r:ReligionNode) "
              "RETURN t.id, r.id")}


@pass_memo.memo("war.holders", r"HOLDS_TITLE|is_dead")
def _held_pairs(conn):
    return tuple((tid, cid) for tid, cid in sorted(_rows(
        conn, "MATCH (c:Character)-[:HOLDS_TITLE]->(t:TitleNode) "
              f"WHERE {de.alive('c')} RETURN t.id, c.id")))


class WarContext:
    def __init__(self, conn, day_ord):
        self.conn = conn
        self.day_ord = day_ord
        # titles: id -> (tier, gold, military, law, name)
        self._title = {r[0]: (r[1], int(r[2]), int(r[3]), r[4] or "", r[5] or r[0])
                       for r in _rows(conn,
                                      "MATCH (t:TitleNode) RETURN t.id, t.tier, "
                                      "coalesce(t.gold, 0), "
                                      "coalesce(t.military_strength, 0), "
                                      "t.succession_law, t.name")}
        # de-facto liege pointers
        self._liege = _liege_map(conn)
        # de-jure liege pointers
        self._dj_liege = _dj_liege_map(conn)
        # living holders (one per title by invariant; sorted pick if not)
        self._ruler = {}
        self._char_titles = {}
        for tid, cid in _held_pairs(conn):
            self._ruler.setdefault(tid, cid)
            self._char_titles.setdefault(cid, []).append(tid)
        # county seats
        self._county_loc = _county_loc_map(conn)
        # state faiths + fervor
        self._faith = _faith_map(conn)
        self._fervor = {r[0]: int(r[1]) for r in _rows(
            conn, "MATCH (r:ReligionNode) RETURN r.id, coalesce(r.fervor, 50)")}
        # opinions + fear between title holders (the pairs war ever asks about) - and a child
        # lord's REGENT, whose regard stands for the ward's realm (regency_rule), titled or not
        rulers = sorted(set(self._ruler.values()) | set(_regents_of_wards(conn)))
        self._op = {}
        self._fearmap = {}
        if rulers:
            for a, b, s in _rows(
                    conn, "MATCH (a:Character)-[o:OPINION_OF]->(b:Character) "
                          "WHERE a.id IN $ids AND b.id IN $ids "
                          "RETURN a.id, b.id, o.score", {"ids": rulers}):
                self._op[(a, b)] = int(s) if s is not None else 0
            try:
                for a, b, s in _rows(
                        conn, "MATCH (a:Character)-[f:FEAR_OF]->(b:Character) "
                              "WHERE a.id IN $ids AND b.id IN $ids "
                              "RETURN a.id, b.id, f.score", {"ids": rulers}):
                    self._fearmap[(a, b)] = int(s) if s is not None else 0
            except Exception:
                pass   # a world without fear edges musters on opinion alone
        self._members = {}
        self._counties = {}
        self._chest_titles = {}
        self._claims = None

    def realm_top(self, tid):
        cur, seen = tid, set()
        while cur in self._liege and cur not in seen and len(seen) < 6:
            seen.add(cur)
            cur = self._liege[cur]
        return cur

    def members(self, top):
        """The de-facto subtree UNDER top (top included), sorted. NB: must
        descend liege chains, not compare ultimate realm_top — a duke under
        a king is not his own realm_top, but his counties are still HIS
        subtree (the v3-probe muster-of-zero-banners lesson)."""
        if top not in self._members:
            out = [top] if top in self._title else []
            for t in self._title:
                if t == top:
                    continue
                cur, seen = t, set()
                while cur in self._liege and cur not in seen and len(seen) < 6:
                    seen.add(cur)
                    cur = self._liege[cur]
                    if cur == top:
                        out.append(t)
                        break
            self._members[top] = sorted(out)
        return self._members[top]

    def strength(self, top, exclude=None):
        if not exclude:
            return sum(self._title[t][2] for t in self.members(top))
        skip = set(self.members(exclude))
        return sum(self._title[t][2] for t in self.members(top) if t not in skip)

    def gold(self, top):
        """The realm's war chest: the gold of EVERY title its ruler holds, one
        query (Argon, war-ambition P2 review 10-26). ruler_ai pools a ruler's top
        title with his counties and pays from the pool, and the market's credits
        (soul_spend) and the weekly tolls land on the Count titles; a player
        Duke's or King's own coin never sweeps up. A gauge that read the top title
        alone under-read all of them. Live read on purpose: peace fixtures mutate
        gold mid-day and the chest gate is rare enough that staleness would cost
        more than it saves; only the ruler's list of titles (bulk-loaded) is
        remembered. A realm with no living holder reads its own title."""
        ids = self._chest_titles.get(top)
        if ids is None:
            r = self._ruler.get(top)
            ids = self._chest_titles[top] = sorted(
                self._char_titles.get(r, ())) if r else [top]
            if top not in ids:
                ids.append(top)
        row = _one(self.conn, "MATCH (t:TitleNode) WHERE t.id IN $ids "
                              "RETURN coalesce(sum(coalesce(t.gold, 0)), 0)", {"ids": ids})
        return int(row[0]) if row and row[0] is not None else 0

    def counties(self, top):
        """[(county_title, county_loc)] of the realm, sorted."""
        if top not in self._counties:
            self._counties[top] = sorted(
                (t, self._county_loc[t]) for t in self.members(top)
                if t in self._county_loc)
        return self._counties[top]

    def border_pair(self, a_top, b_top):
        """First (our_county_title, their_county_title) sharing a border."""
        ours = self.counties(a_top)
        theirs = self.counties(b_top)
        if not ours or not theirs:
            return None
        their_by_loc = {loc: tid for tid, loc in theirs}
        bs = _borders_all(self.conn)
        if bs is not None:
            rows = [(x, y) for _, x in ours for y in bs.get(x, ()) if y in their_by_loc]
        else:
            rows = _rows(self.conn,
                         "MATCH (x:LocationNode)-[:BORDERS]-(y:LocationNode) "
                         "WHERE x.id IN $a AND y.id IN $b "
                         "RETURN x.id, y.id",
                         {"a": [loc for _, loc in ours],
                          "b": [loc for _, loc in theirs]})
        if not rows:
            return None
        x_loc, y_loc = sorted((r[0], r[1]) for r in rows)[0]
        our_by_loc = {loc: tid for tid, loc in ours}
        return our_by_loc[x_loc], their_by_loc[y_loc]

    def ruler_of(self, top):
        return self._ruler.get(top)

    def is_demesne(self, tid):
        """world-titles W1: a title whose de facto liege is held by the SAME
        living man is a demesne sub-title (a king's seat duchy, a duke's seat
        county): never a realm of its own, never a war target, never a
        'fellow vassal'."""
        up = self._liege.get(tid)
        r = self._ruler.get(tid)
        return bool(up and r and self._ruler.get(up) == r)

    def opinion(self, a_cid, b_cid):
        if not a_cid or not b_cid:
            return 0
        return self._op.get((a_cid, b_cid), 0)

    def fear(self, a_cid, b_cid):
        if not a_cid or not b_cid:
            return 0
        return self._fearmap.get((a_cid, b_cid), 0)

    def esteem(self, a_cid, b_cid):
        """a's ESTEEM_OF b as virtues.esteem_effective reads it (an envious
        regard counts as contempt), -100..100; 0 with no edge. Loaded once,
        on first ask, for every pair of living title holders (R7)."""
        if not a_cid or not b_cid:
            return 0
        est = self.__dict__.get("_esteem")
        if est is None:
            est = {}
            rulers = sorted(set(self._ruler.values()) | set(_regents_of_wards(self.conn)))
            if rulers:
                try:
                    from db import virtues
                    for a, b, s, rp in _rows(
                            self.conn,
                            "MATCH (a:Character)-[e:ESTEEM_OF]->(b:Character) "
                            "WHERE a.id IN $ids AND b.id IN $ids "
                            "RETURN a.id, b.id, e.score, e.reproach",
                            {"ids": rulers}):
                        est[(a, b)] = virtues.esteem_effective(s, rp)
                except Exception:
                    est = {}   # a world without esteem judges on opinion alone
            self._esteem = est
        return est.get((a_cid, b_cid), 0)

    def faith_of(self, top):
        return self._faith.get(top)

    def fervor_of(self, faith_id):
        return self._fervor.get(faith_id, 50)

    def ruler_excommunicated(self, top):
        cid = self.ruler_of(top)
        if not cid:
            return False
        try:
            row = _one(self.conn,
                       "MATCH (c:Character {id: $c}) "
                       "RETURN coalesce(c.excommunicated, false)", {"c": cid})
            return bool(row and row[0])
        except Exception:
            return False   # pre-religion-M13 world: no column, no excommunicates

    def truces(self):
        """All live truce pairs, loaded once per evaluation day."""
        if not hasattr(self, "_truces"):
            rows = _rows(self.conn,
                         "MATCH (x:TitleNode)-[tr:TRUCE_WITH]->(y:TitleNode) "
                         "RETURN x.id, y.id, tr.until_day")
            self._truces = [(r[0], r[1], int(r[2]) if r[2] is not None else 0)
                            for r in rows]
        return self._truces

    def truce_between(self, a, b):
        for x, y, until in self.truces():
            if until >= self.day_ord and {x, y} == {a, b}:
                return True
        return False

    def claims(self):
        """[(claimant_cid, title_id, kind, expires_day)] sorted."""
        if self._claims is None:
            try:
                rows = _rows(self.conn,
                             "MATCH (c:Character)-[cl:CLAIM_ON]->(t:TitleNode) "
                             f"WHERE {de.alive('c')} "
                             "RETURN c.id, t.id, cl.kind, cl.expires_day")
                self._claims = sorted((r[0], r[1], r[2] or "",
                                       int(r[3]) if r[3] is not None else 0)
                                      for r in rows)
            except Exception:
                self._claims = []
        return self._claims

    def realm_of_character(self, cid):
        """The de-facto realm top of the highest title this soul holds."""
        tids = self._char_titles.get(cid) or []
        if not tids:
            return None
        tids = sorted(tids, key=lambda t: (
            -de.TIER_ORDER.get(self._title.get(t, ("",))[0], 0), t))
        return self.realm_top(tids[0])

    def char_in_realm(self, cid, top):
        """Does this soul hold ANY title inside top's subtree? (A duke under
        a king is still 'of' his own duchy — realm_of_character climbs to
        the king and lies about that; the 5-kingdom-world lesson.)"""
        tids = self._char_titles.get(cid) or []
        if not tids:
            return False
        member_set = set(self.members(top))
        return any(t in member_set for t in tids)

    def de_jure_subtree(self, top):
        """Titles whose de-jure chain climbs to top (top excluded), sorted."""
        out = []
        for t in self._title:
            cur, seen = t, set()
            while cur in self._dj_liege and cur not in seen and len(seen) < 6:
                seen.add(cur)
                cur = self._dj_liege[cur]
                if cur == top:
                    out.append(t)
                    break
        return sorted(out)

    def title_name(self, tid):
        entry = self._title.get(tid)
        return _collapse_name(entry[4]) if entry else tid


# ---------------------------------------------------------------------------
# Active wars / truces
# ---------------------------------------------------------------------------

def active_wars(conn):
    rows = _rows(conn,
                 "MATCH (w:WarNode) WHERE w.status IN ['herald', 'raging'] "
                 "RETURN w.id, w.cb, w.attacker_title, w.defender_title, "
                 "w.goal_title, w.claimant_cid, w.started_day, w.status, "
                 "w.score, w.holy, w.detail, w.tier")
    keys = ("id", "cb", "attacker_title", "defender_title", "goal_title",
            "claimant_cid", "started_day", "status", "score", "holy",
            "detail", "tier")
    return sorted((dict(zip(keys, r)) for r in rows), key=lambda w: w["id"])


def _truce_between(conn, a_top, b_top, day_ord):
    rows = _rows(conn,
                 "MATCH (x:TitleNode)-[tr:TRUCE_WITH]-(y:TitleNode) "
                 "WHERE x.id = $a AND y.id = $b RETURN tr.until_day",
                 {"a": a_top, "b": b_top})
    return any(r[0] is not None and int(r[0]) >= day_ord for r in rows)


def war_allies(war, side=None):
    """The allies who have joined (or been recorded to join at the muster)
    a war's sides: {"attacker": [tid], "defender": [tid]}, or one side's
    list. Pure of the war dict's detail (Realm Statecraft 3.2, Argon F7/F8)."""
    al = _det((war or {}).get("detail")).get("allies") or {}
    if side is not None:
        return list(al.get(side) or [])
    return {"attacker": list(al.get("attacker") or []),
            "defender": list(al.get("defender") or [])}


def side_tops(war, side):
    """The leader of a side, then his allies."""
    top = war["attacker_title"] if side == "attacker" else war["defender_title"]
    return [top] + [a for a in war_allies(war, side) if a != top]


def _tops_at_war(wars):
    """Every title in the field: both leaders AND their allies (an ally at
    war cannot declare a war of his own - Realm Statecraft 3.2)."""
    out = set()
    for w in wars:
        out.add(w["attacker_title"])
        out.add(w["defender_title"])
        for side in ("attacker", "defender"):
            out.update(war_allies(w, side))
    return out


# ---------------------------------------------------------------------------
# The daily pass — cursor replays every missed day, no clamp, no window.
# ---------------------------------------------------------------------------

def daily_pass(conn, today_ord, events):
    configure(conn)
    state = _load_state(conn)
    cursor = int(state.get("cursor") or 0)
    if cursor >= today_ord:
        return 0
    if cursor == 0:
        cursor = today_ord - 1   # birth: no history to replay before the epic
    if "mil_cap" not in state:
        # The caps were genesis strengths, snapshotted once BEFORE any muster
        # deducted (M2a). Since the military options epic they are the
        # people's room in arms, re-read whenever the people change.
        state["mil_cap"] = refresh_caps(conn)
    days = 0
    _PASS_STATE["state"] = state     # R4: a peace's war_dead log lands in it
    try:
        for d in range(cursor + 1, today_ord + 1):
            try:
                _run_day(conn, d, d == today_ord, events, state)
            except Exception as exc:
                print(f"[war] day {d} pass error: {exc}")
            days += 1
    finally:
        _PASS_STATE["state"] = None
    state["cursor"] = today_ord
    _save_state(conn, state)
    return days


def refresh_caps(conn, state=None):
    """{title_id: cap} — BANNERS COUNTED FROM PEOPLE (military options). A
    county's cap is its people's room in arms (cap × the lord's target share
    for arms); a realm title's is its household (knights, companies, a sliver
    of its seat's people). Where no people are known the title's own
    strength stands, as it did at genesis. Also re-reads every title's
    strength from the people at once, so a cap is never below the facade it
    governs. Pass the war state to have the caps written into it."""
    caps = {r[0]: int(r[1]) for r in _rows(
        conn, "MATCH (t:TitleNode) RETURN t.id, "
              "coalesce(t.military_strength, 0)")}
    try:
        from db import manpower
        mst = manpower.load_state(conn)
        manpower.ensure_all(conn, mst)
        men = _company_men_by_title(conn) or {}
        away = manpower.away_banners(conn)
        p_top, p_kb, _ = manpower._player_top_knight_banners(
            conn, include_riding=True)
        for county_id, people in sorted((mst.get("counties") or {}).items()):
            tid = manpower.title_of_county(conn, county_id)
            if not tid:
                continue
            kn_add = p_kb if tid == p_top else 0
            caps[tid] = int(round(
                people["cap"] * people["target"]["arms"] / 100.0)) + kn_add
            s = manpower.sync_strength(conn, mst, tid, away=away,
                                       company_men=int(men.get(tid) or 0))
            if s > caps[tid]:
                caps[tid] = int(s)
        for r in _rows(conn, "MATCH (t:TitleNode) WHERE t.tier IN "
                             "['Duke', 'King', 'Emperor'] RETURN t.id, t.tier"):
            caps[r[0]] = int(manpower.household_strength(
                conn, mst, r[0], r[1], companies=int(men.get(r[0]) or 0),
                include_riding=True))
            manpower.sync_strength(conn, mst, r[0], away=away,
                                   company_men=int(men.get(r[0]) or 0))
        manpower.save_state(conn, mst)
    except Exception as exc:
        print(f"[war] manpower caps unavailable, strengths stand: {exc}")
    if state is not None:
        state["mil_cap"] = caps
    return caps


def _company_men_by_title(conn, fstate=None):
    """{title_id: men serving in hired companies} — they ride as their own
    banners (finance_military.company_banners), so the levy pool leaves
    them out. Empty when no company was ever hired."""
    try:
        from db import finance_engine as _fe, finance_military as _fm
        st = fstate if fstate is not None else _fe._load_state(conn)
        out = {}
        for r in _rows(conn, "MATCH (t:TitleNode) RETURN t.id"):
            n = int(_fm.company_men(st, r[0]) or 0)
            if n:
                out[r[0]] = n
        return out
    except Exception as exc:
        print(f"[war] company roll unavailable: {exc}")
        return {}


_HOME_COUNTY = {}      # a place -> its County (the containment never changes; _county_adders' seat walk)


def _county_adders(conn, tid):
    """The war works of a title's seat county (finance_works.military_adders):
    company_slots, levy_edge, muster_days (negative = faster), march_mult.
    A Duke's or King's capital is his Duchy/Kingdom node, which holds no works
    (Argon, war-ambition review 10-25: every ruler's walls, armoury and levy
    works read as nothing): his works are those of a county he holds (the first
    by id, as finance_engine._npc_seat's fallback), else of the county he lives
    in (a duke often holds no Count title of his own)."""
    try:
        from db import finance_works as _fw
        row = _one(conn, "MATCH (t:TitleNode {id: $t})-[:CAPITAL_LOCATION]->"
                         "(l:LocationNode) RETURN l.type, l.blob", {"t": tid})
        if row and row[0] != "County":
            seat = _one(conn, "MATCH (h:Character)-[:HOLDS_TITLE]->(:TitleNode {id: $t}) "
                              "MATCH (h)-[:HOLDS_TITLE]->(:TitleNode {tier: 'Count'})"
                              "-[:CAPITAL_LOCATION]->(l:LocationNode {type: 'County'}) "
                              "RETURN l.id, l.blob ORDER BY l.id LIMIT 1", {"t": tid})
            if seat is None:
                home = _one(conn, "MATCH (h:Character)-[:HOLDS_TITLE]->(:TitleNode {id: $t}) "
                                  "RETURN coalesce(h.home_id, '') ORDER BY h.id LIMIT 1", {"t": tid})
                hid = home[0] if home and home[0] else ""
                if hid:
                    if hid not in _HOME_COUNTY:
                        _HOME_COUNTY[hid] = _county_of(conn, hid) or ""
                    cty = _HOME_COUNTY[hid]
                    if cty:
                        seat = _one(conn, "MATCH (l:LocationNode {id: $c}) RETURN l.id, l.blob", {"c": cty})
            if seat is not None:
                row = seat
        blob = json.loads(row[1]) if row and row[1] else {}
        return _fw.military_adders(blob)
    except Exception:
        return {}


def _muster_days(conn, side, top):
    """Attackers gather 21 days, defenders 14 — an armoury at the seat
    (military options) shaves days off; never below a week."""
    base = MUSTER_DAYS_ATK if side == "attacker" else MUSTER_DAYS_DEF
    return max(7, base + int(_county_adders(conn, top).get("muster_days") or 0))


def _run_day(conn, day_ord, is_today, events, state):
    wars = active_wars(conn)
    wars_dirty = False

    def _wars():
        nonlocal wars, wars_dirty
        if wars_dirty:
            wars = active_wars(conn)
            wars_dirty = False
        return wars

    # 1. Herald fuses: a declared war becomes legally live on delivery day.
    for w in wars:
        if w["status"] != "herald":
            continue
        det = _det(w["detail"])
        if int(det.get("delivery_day") or 0) <= day_ord:
            _instrument_effect(conn, w, "declaration", day_ord, events, state)
            wars_dirty = True

    # 2. Musters complete: banners leave the fields and become a host (M2a).
    ctx_m = None
    for w in _wars():
        if w["status"] != "raging":
            continue
        raid = _is_raid(w)   # R1: riders saddle in days, not weeks
        for side in ("attacker", "defender"):
            top = w["attacker_title"] if side == "attacker" else w["defender_title"]
            min_days = (
                (RAID_MUSTER_DAYS_ATK if side == "attacker" else RAID_MUSTER_DAYS_DEF)
                if raid else 7
            )
            if int(w["started_day"]) + min_days > day_ord:
                continue
            if _one(conn, "MATCH (h:HostNode {id: $id}) RETURN h.id",
                    {"id": f"host_{w['id']}_{top}"}):
                continue
            mdays = min_days if raid else _muster_days(conn, side, top)
            if int(w["started_day"]) + mdays <= day_ord:
                ctx_m = ctx_m or WarContext(conn, day_ord)
                _complete_muster(conn, ctx_m, w, side, day_ord)
                wars_dirty = True
    for w in _wars():
        cl = w.get("claimant_cid") or ""
        if cl and (w.get("cb") or "") in ("cb_claim", "cb_succession"):
            if _one(conn, "MATCH (c:Character {id: $c}) "
                          "WHERE coalesce(c.is_dead, false) = true RETURN c.id",
                    {"c": cl}):
                _end_invalid_war(conn, w, day_ord,
                                 "the claimant has died and the cause dies with him",
                                 events=events)
                wars_dirty = True

    # 2b. M6: an armed field left unfought lands a day late with its
    # original keys — BEFORE today's march (the sweep must read the same
    # banners yesterday's inline battle would have; today's attrition
    # falls after, keeping the attr->casualties->attr sequence identical)
    # and BEFORE today's campaign/drift (drift on a sweep day must read
    # the post-battle score, and a lingering arm must never trail a newer
    # week's fight). Gated on the WRITTEN battle_pending fact — player-
    # absent worlds never carry one, so the replay path is untouched.
    for w in _wars():
        if w["status"] != "raging":
            continue
        bp = _det(w["detail"]).get("battle_pending") or {}
        if bp and int(bp.get("day") or 0) < day_ord:
            try:
                resolve_armed_battle(conn, w, events, state=state)
                wars_dirty = True
            except Exception as exc:
                print(f"[war] armed sweep skipped: {exc}")

    # 2b2. M6: a captive player's guaranteed release — gated ONLY on the
    # live-written captivity blob + edge (absent worlds carry neither, so
    # the replay path never branches here).
    if state.get("captivity"):
        try:
            from db import war_field as _wf
            _wf.captivity_release(conn, day_ord, state, events)
            wars_dirty = True
        except Exception as exc:
            print(f"[war] captivity release skipped: {exc}")

    # 2c. Tier-A: the attacker's host marches on the goal (M4-lite). The
    # journey is a pure PROJECTION — the ledger resolves the war either way.
    for w in _wars():
        if w["status"] == "raging" and w.get("tier") == "A":
            try:
                _march_pass(conn, w, day_ord, events)
                wars_dirty = True
            except Exception as exc:
                print(f"[war] march pass skipped: {exc}")

    # 2d. M7: the siege ledger — the host that reached the goal sits down
    # before it. Works derive closed-form; live daily drain tracks stores & morale.
    for w in _wars():
        if w["status"] != "raging":
            continue
        try:
            _siege_pass(conn, w, day_ord, events)
            wars_dirty = True
        except Exception as exc:
            print(f"[war] siege pass skipped: {exc}")

    # 2e. Epic F1-B: advance map-visible siege supply carts (intercept/arrive).
    try:
        from db import econ as _econ, supply_carts as _sc
        _est = _econ.load(conn)
        if isinstance(_est, dict) and (_est.get("supply_carts") or {}):
            _sc_out = _sc.daily_step(conn, _est, day_ord, events)
            if any(_sc_out.values()):
                _econ.save(conn, _est)
                wars_dirty = True
    except Exception as exc:
        print(f"[war] supply carts skipped: {exc}")

    # 3. Weekly campaign step per raging war, staggered by war id.
    for w in _wars():
        if w["status"] != "raging":
            continue
        if day_ord % EVAL_PERIOD_DAYS == zlib.crc32(w["id"].encode()) % EVAL_PERIOD_DAYS:
            _campaign_week(conn, w, day_ord, events, state=state)
            wars_dirty = True
        elif day_ord % DRIFT_PERIOD_DAYS == zlib.crc32(w["id"].encode()) % DRIFT_PERIOD_DAYS:
            _drift_score(conn, w, day_ord)
            wars_dirty = True

    # 4. The fields refill: weekly replenishment toward the genesis caps.
    _manpower_week(conn, state, day_ord)

    # 5. Weekly declaration evaluation, staggered by realm.
    ctx = None
    if len(_wars()) < MAX_CONCURRENT_WARS:
        due = [t for t in _evaluators(conn)
               if day_ord % EVAL_PERIOD_DAYS == zlib.crc32(t.encode()) % EVAL_PERIOD_DAYS]
        for ev_tid in due:
            cur_wars = _wars()
            if len(cur_wars) >= MAX_CONCURRENT_WARS:
                break
            if ctx is None:
                ctx = WarContext(conn, day_ord)
                # ONE temperament read for every ruler evaluating today.
                from db import temperament
                ctx._vals = temperament.values_for(
                    conn, [r for r in (ctx.ruler_of(t) for t in due) if r])
            if _evaluate_realm(conn, ctx, ev_tid, day_ord, events,
                               wars=cur_wars, state=state):
                wars_dirty = True
    cur_wars = _wars()
    if len(cur_wars) < MAX_CONCURRENT_WARS and sum(1 for w in cur_wars if _det(w["detail"]).get("private")) < MAX_CONCURRENT_PRIVATE_WARS:
        for ev_tid in [t for t in _vassal_evaluators(conn) if day_ord % EVAL_PERIOD_DAYS == zlib.crc32(f"priv|{t}".encode()) % EVAL_PERIOD_DAYS]:
            cur_wars = _wars()
            if len(cur_wars) >= MAX_CONCURRENT_WARS or sum(1 for w in cur_wars if _det(w["detail"]).get("private")) >= MAX_CONCURRENT_PRIVATE_WARS: break
            ctx = ctx or WarContext(conn, day_ord)
            if _evaluate_private_vassal(conn, ctx, ev_tid, day_ord, events, wars=cur_wars, state=state): wars_dirty = True

    # 6. War ambitions (war-ambition P1): the monthly re-judge of every ruler
    # who is preparing a war. Cheap on a quiet day: no ambition, no work.
    if state.get("ambitions"):
        try:
            _ambition_pass(conn, state, day_ord, events, ctx)
        except Exception as exc:
            print(f"[war] ambition pass skipped: {exc}")


_EVAL_CACHE = {}


def _evaluators(conn):
    """Kings + dukes, PLUS every Count title with no de facto liege (an
    independent count is a realm of his own: he can declare and be
    targeted - world-titles). The King/Duke/Count tier sets never change at
    runtime (conquest moves holders and fealty, never tiers) so they are
    cached per connection; the independent counts DO change at runtime
    (fealty moves), so they are recomputed on every call from the
    pass-memoised liege map (set difference in Python, Kuzu law)."""
    key = id(conn)
    if key not in _EVAL_CACHE:
        kd, cnts = [], []
        for tid, tier in _rows(conn, "MATCH (t:TitleNode) WHERE t.tier IN "
                                     "['King', 'Duke', 'Count'] RETURN t.id, t.tier"):
            (cnts if tier == "Count" else kd).append(tid)
        _EVAL_CACHE.clear()   # one live conn at a time; don't hoard handles
        _EVAL_CACHE[key] = (sorted(kd), sorted(cnts))
    kd, cnts = _EVAL_CACHE[key]
    lieges = _liege_map(conn)
    free = [t for t in cnts if t not in lieges]
    # W1: a title held by the same living man as its de facto liege is a
    # demesne sub-title (a king's seat duchy), not a realm: drop it. Holders
    # are read live (they move at runtime), once per call.
    held = {}
    for tid, cid in _held_pairs(conn):
        held.setdefault(tid, cid)
    out = set(kd) | set(free)
    return sorted(t for t in out
                  if not (t in lieges and held.get(t)
                          and held.get(lieges[t]) == held[t]))


def _vassal_evaluators(conn):
    """Sworn Dukes/Counts (excluding demesne) eligible for private or independence wars."""
    if id(conn) not in _EVAL_CACHE: _evaluators(conn)
    kd, cnts = _EVAL_CACHE[id(conn)]
    lieges, held = _liege_map(conn), {}
    for tid, cid in _held_pairs(conn): held.setdefault(tid, cid)
    return sorted(t for t in (set(kd) | set(cnts)) if t in lieges and not (held.get(t) and held.get(lieges[t]) == held[t]))


# ---------------------------------------------------------------------------
# Declarations
# ---------------------------------------------------------------------------

def war_appetite(vals, martial):
    """(min_ratio, p_mult) for one AI ruler: how weak a neighbour he must see
    before he will declare, and how readily he looks for a cause.

    aggression a in [-1, 1], a weighted sum of temperament axes (each /100):
      + 0.30 boldness   + 0.25 ambition   + 0.10 vengefulness
      - 0.15 compassion - 0.20 rationality
      + 0.25 * (martial - 10) / 10        (martial is 0..20)
    min_ratio: 0.8 at a=0; the aggressive fall to 0.55 (a=+1, slope 0.25), the
      cautious rise to 1.2 (a=-1, slope 0.40). Clamped to [0.55, 1.2].
    p_mult: 1.0 at a=0; 2.5 at a=+1 (slope 1.5); 0.3 at a=-1 (slope 0.7).
    Pure: no rng, no I/O."""
    v = vals or {}
    g = lambda k: float(v.get(k, 0)) / 100.0
    a = (0.30 * g("boldness") + 0.25 * g("ambition") + 0.10 * g("vengefulness")
         - 0.15 * g("compassion") - 0.20 * g("rationality")
         + 0.25 * (float(martial) - 8.0) / 10.0)
    a = max(-1.0, min(1.0, a))
    if a >= 0:
        ratio, mult = MIN_STRENGTH_RATIO - 0.25 * a, 1.0 + 1.5 * a
    else:
        ratio, mult = MIN_STRENGTH_RATIO - 0.40 * a, 1.0 + 0.7 * a
    return (max(APPETITE_FLOOR_RATIO, min(APPETITE_CAP_RATIO, ratio)), mult)


def strength_factor(ratio, min_ratio=None):
    """The strength term of an AI declaration's odds: zero below the ruler's
    own threshold (default MIN_STRENGTH_RATIO), rising one-for-one with the
    ratio up to 2.0."""
    if min_ratio is None:
        min_ratio = MIN_STRENGTH_RATIO
    return max(0.0, min(2.0, ratio) - min_ratio)


def _appetite_of(conn, ctx, ruler):
    """A ruler's (min_ratio, p_mult), read once per pass and cached on ctx."""
    cache = ctx.__dict__.setdefault("_appetite", {})
    if ruler not in cache:
        from db import temperament
        vals = ctx.__dict__.get("_vals", {}).get(ruler)
        if vals is None:
            vals = temperament.values_for(conn, [ruler])[ruler]
        cache[ruler] = war_appetite(vals, martial_of(conn, ruler))
    return cache[ruler]


# Realm Statecraft wave 3 (plan 3.3): the temperament weight on each cause.
# Mean-1 reweightings - an even temper (axis 0) leaves a cause's p exactly as
# it was - so the declaration rate moves only with the spread of tempers:
# zeal weighs the holy war and the excommunicated, ambition the de jure,
# blood, pressed claim and fealty causes, vengefulness the border raid
# against a RIVAL (any other raid is unweighted). Demand fealty is the bold and
# ambitious ruler's alone (war_catalog.DEMAND_FEALTY_MIN_AXIS).
CAUSE_AXIS = {"cb_holy_war": "zeal", "cb_excommunicated": "zeal",
              "cb_de_jure": "ambition", "cb_succession": "ambition",
              "cb_claim": "ambition", "cb_demand_fealty": "ambition",
              "cb_independence": "ambition"}
CAUSE_WEIGHT_MIN, CAUSE_WEIGHT_MAX = 0.25, 1.75


def cause_weight(cb_id, vals, rival=False):
    """The temperament multiplier on cause `cb_id`'s weekly p for a ruler of
    values `vals` (temperament, -100..100). Pure."""
    v = vals or {}
    if cb_id == "cb_demand_fealty":
        floor = getattr(war_catalog, "DEMAND_FEALTY_MIN_AXIS", 20)
        if float(v.get("boldness", 0)) < floor or float(v.get("ambition", 0)) < floor:
            return 0.0
    if cb_id == "cb_border_raid":
        if not rival:
            return 1.0
        axis = "vengefulness"
    else:
        axis = CAUSE_AXIS.get(cb_id)
        if not axis:
            return 1.0
    w = 1.0 + float(v.get(axis, 0)) / 100.0
    return max(CAUSE_WEIGHT_MIN, min(CAUSE_WEIGHT_MAX, w))


def grievance_factor(op):
    """R7: the declaration odds' weight from the declaring ruler's OPINION of
    the target's ruler (-100..100), smooth: 0 at GRIEVANCE_LIKED_OP and above
    (he will not strike a man he likes), GRIEVANCE_INDIFFERENT at 0 (most
    far-apart rulers hold no opinion at all), 1.0 at GRIEVANCE_DISLIKE_OP,
    GRIEVANCE_HATE_MAX at GRIEVANCE_HATE_OP and below. Linear between. Pure."""
    op = float(op or 0)
    if op >= GRIEVANCE_LIKED_OP:
        return 0.0
    if op >= 0:
        return GRIEVANCE_INDIFFERENT * (1.0 - op / GRIEVANCE_LIKED_OP)
    if op >= GRIEVANCE_DISLIKE_OP:
        return GRIEVANCE_INDIFFERENT + (1.0 - GRIEVANCE_INDIFFERENT) * (op / GRIEVANCE_DISLIKE_OP)
    if op >= GRIEVANCE_HATE_OP:
        return 1.0 + (GRIEVANCE_HATE_MAX - 1.0) * (
            (op - GRIEVANCE_DISLIKE_OP) / (GRIEVANCE_HATE_OP - GRIEVANCE_DISLIKE_OP))
    return GRIEVANCE_HATE_MAX


def esteem_factor(est):
    """R7: his ESTEEM of the target's ruler (-100..100): contempt for the man's
    deeds whets the appetite up to ESTEEM_CONTEMPT_MAX, regard cools it down
    to ESTEEM_REGARD_MIN; 1.0 with no esteem either way. Linear. Pure."""
    e = max(-100.0, min(100.0, float(est or 0)))
    if e < 0:
        return 1.0 + (ESTEEM_CONTEMPT_MAX - 1.0) * (-e / 100.0)
    return 1.0 - (1.0 - ESTEEM_REGARD_MIN) * (e / 100.0)


def fear_factor(fear):
    """R7: his FEAR of the target's ruler (0..100) slows his hand, down to
    FEAR_DETER_MIN at 100. The target's fear of HIM adds nothing: the strength
    terms already count what he can do. Linear. Pure."""
    f = max(0.0, min(100.0, float(fear or 0)))
    return 1.0 - (1.0 - FEAR_DETER_MIN) * (f / 100.0)


def regard_factor(ctx, ruler_a, ruler_b, rival=False):
    """(grievance, esteem x fear) for ruler_a looking at ruler_b (R7). A rival
    is a grievance of his own: never below GRIEVANCE_RIVAL_FLOOR - unless he
    likes the man after all (opinion at GRIEVANCE_LIKED_OP or above)."""
    g = grievance_factor(ctx.opinion(ruler_a, ruler_b))
    if rival and g > 0:
        g = max(g, GRIEVANCE_RIVAL_FLOOR)
    return g, esteem_factor(ctx.esteem(ruler_a, ruler_b)) * fear_factor(
        ctx.fear(ruler_a, ruler_b))


def ward_deterrence(conn, ctx, atk_ruler, def_ruler):
    """War-declaration multiplier (0.05..0.30, else 1.0) when `def_ruler` holds `atk_ruler`'s child as a ward."""
    if not atk_ruler or not def_ruler or atk_ruler == def_ruler: return 1.0
    hosts = ctx.__dict__.get("_ward_hosts")
    if hosts is None:
        try: from db import kin_abroad; hosts = kin_abroad.ward_hostage_pairs(conn, ctx.day_ord)
        except Exception: hosts = {}
        ctx._ward_hosts = hosts
    if not hosts.get((atk_ruler, def_ruler)): return 1.0
    comp = int((_vals_of(conn, ctx, atk_ruler) or {}).get("compassion") or 0)
    return WARD_HOSTAGE_DETER_CRUEL if comp <= -40 else (WARD_HOSTAGE_DETER_LOVING if comp >= 40 else WARD_HOSTAGE_DETER)


def _regents_of_wards(conn):
    """[the regent's cid] while the player is a child under one (regency_rule), else []: his
    opinions, fears, esteem and rivals are read into the war context beside the title holders',
    because the war pass judges the ward's realm by the REGENT's regard of its neighbours."""
    try:
        from db import regency_rule
        pid = regency_rule._player(conn)
        if not pid or not regency_rule._minor_by_age(conn, pid):
            return []
        reg = regency_rule.rules(conn)
        return [reg["regent_cid"]] if reg else []
    except Exception as exc:
        print(f"[war] regent's regard unread: {exc}")
        return []


def _vals_of(conn, ctx, cid):
    """A ruler's nine values, through the pass's one bulk read (ctx._vals)."""
    cache = ctx.__dict__.setdefault("_vals", {})
    if cid not in cache:
        from db import temperament
        cache[cid] = temperament.values_for(conn, [cid])[cid]
    return cache[cid]


def _rivals_of(conn, ctx):
    """{ruler cid: {rival ruler cids}} - IS_RIVAL either way between living
    title holders, read ONCE per pass and cached on ctx."""
    cache = ctx.__dict__.get("_rivals")
    if cache is None:
        cache = {}
        rulers = sorted(set(ctx._ruler.values()) | set(_regents_of_wards(conn)))
        if rulers:
            try:
                for a, b in _rows(conn, "MATCH (a:Character)-[:IS_RIVAL]->(b:Character) "
                                        "WHERE a.id IN $ids AND b.id IN $ids "
                                        "RETURN a.id, b.id", {"ids": rulers}):
                    cache.setdefault(a, set()).add(b)
                    cache.setdefault(b, set()).add(a)
            except Exception:
                cache = {}
        ctx._rivals = cache
    return cache


# H3 (review 10-25): a lord counts the field, the walls and the enemy's friends
# before he marches, not banners alone. In the s9 copy attackers won 1 war in 9
# because the declaration weighed only the banner ratio while the battle added
# the defender's ground, his liege's relief and his walls.
# Walls are not a FIELD edge: they bite in the siege (_resolve_assault's storm
# toll is 2.0 + walls_bonus x the besiegers, the larder +SUPPLY_PER_WALL days a
# level). The lord prices one point of walls_bonus at this many edge points - a
# judgement constant, applied AFTER battle_math's own clamp on the field edge.
JUDGE_WALLS_PTS = 2.0


def _ratio_of_margin(margin):
    """The banner ratio that would give `margin` expected battle points on
    banners ALONE (the inverse of battle_math's power, +/-8 over the ratio):
    the lord's expected margin spoken on the old ratio scale, so the ruler's
    min_ratio and strength_factor keep their meaning. Pure."""
    adv = min(0.999, 0.5 + float(margin) / 16.0)
    if adv <= 0.0:
        return 0.0
    return adv / (1.0 - adv)


def _judged_edge(conn, ctx, top, defending, exclude=None):
    """(field edge, walls pts) of the host `top` would raise, read from the
    same terms _host_edge sums for a real host: drilled quality (the realm's
    banner-weighted title tier), drill, hired companies, the seat's levy
    works and the ruler's martial hand (knights and orations are unknown
    before the muster). A DEFENDER adds his ground, and his liege's relief
    when that can reach the field (the player's plea; see below); his
    seat's walls are priced apart, for the siege. Cached on ctx per pass."""
    cache = ctx.__dict__.setdefault("_judge_edge", {})
    key = (top, bool(defending), exclude or "")
    if key in cache:
        return cache[key]
    from db import finance_engine as _fe, finance_military as _fm
    state = ctx.__dict__.get("_judge_state")
    if state is None:
        state = ctx._judge_state = _fe._load_state(conn)
    skip = set(ctx.members(exclude)) if exclude else set()
    con = {t: ctx._title[t][2] for t in ctx.members(top)
           if t not in skip and t in ctx._title and ctx._title[t][2] > 0}
    edge = _quality_pts(ctx, con)
    edge += _fm.drill_edge(state, top)
    edge += float(_fm.company_edge(state, top) or 0.0)
    adders = _county_adders(conn, top)
    edge += float(adders.get("levy_edge") or 0.0)
    ruler = ctx.ruler_of(top)
    if ruler:
        edge += martial_of(conn, ruler) / MARTIAL_DIV
    walls = 0.0
    if defending:
        edge += DEFENDER_GROUND
        # the liege's relief reaches a field only through the player's leaguer plea or a relief host
        # come up to his walls (resolve_battle); an AI-vs-AI war is positionless and never sees it, so a
        # lord counts it only against the player who holds of a liege
        if ctx.realm_top(top) != top and _player_war_top(conn, ctx)[1] == top:
            edge += RELIEF_EDGE
        walls = (int(adders.get("walls") or 0) * _fm.WALLS_PER_LEVEL
                 * JUDGE_WALLS_PTS)
    cache[key] = (edge, walls)
    return cache[key]


def _judged_morale(conn, ctx, top):
    """Unpaid morale shock for `top` (passed to battle_math via morale_delta, cached per pass)."""
    cache = ctx.__dict__.setdefault("_judge_morale", {})
    if top in cache:
        return cache[top]
    state = ctx.__dict__.get("_judge_state")
    if state is None:
        from db import finance_engine as _fe
        state = ctx._judge_state = _fe._load_state(conn)
    cache[top] = unpaid_morale_penalty(conn, top, fin_state=state)
    return cache[top]


def _judged_banners(ctx, atk_top, def_top, allies_a=(), allies_d=()):
    """(attacker banners, defender banners) as the lord counts them. PROMISED
    allies (war-ambition P1, Revision 1 item 6; none unless a caller names them)
    count at most AI_CALL_MAX a side - the number an AI leader calls - each
    weighted COMMIT_ALLY / HOST_COMMIT_FRAC: an ally sends COMMIT_ALLY of his
    realm, the principal's own host is HOST_COMMIT_FRAC of his, so in the
    principal's units an ally adds that share of his realm's strength."""
    exc_a = def_top if def_top in ctx.members(atk_top) else None
    exc_d = atk_top if atk_top in ctx.members(def_top) else None
    sa = ctx.strength(atk_top, exclude=exc_a) if exc_a else ctx.strength(atk_top)
    sd = ctx.strength(def_top, exclude=exc_d) if exc_d else ctx.strength(def_top)
    if allies_a or allies_d:
        try:
            from db import alliances
            cap = int(alliances.AI_CALL_MAX)
        except Exception:
            cap = 2
        w = COMMIT_ALLY / HOST_COMMIT_FRAC
        # the STRONGEST cap allies, as alliances.ai_calls calls them (an
        # alphabetical cut left a strong kingdom's pact uncounted behind two weak counties')
        def strongest(allies):
            return sorted(allies, key=lambda x: (-ctx.strength(x), x))[:cap]
        sa += sum(ctx.strength(x) for x in strongest(allies_a)) * w
        sd += sum(ctx.strength(x) for x in strongest(allies_d)) * w
    return sa, sd


def _raid_party_strengths(ctx, atk_top, def_top):
    """(attacker, defender) banners of the parties a raid would muster
    (_complete_muster's raid rule): each side's ruler's own titles plus the
    attacker's border county and the raided county. Their RAID_SHARE cancels
    in a ratio, so the full strengths are returned."""
    bp = ctx.border_pair(atk_top, def_top)
    if not bp:
        return 0, 0

    def side(top, extra):
        r = ctx.ruler_of(top)
        keys = {t for t in ctx.members(top) if t == top or (r and ctx.ruler_of(t) == r)}
        keys.add(extra)
        return sum(ctx._title[t][2] for t in keys if t in ctx._title)
    return side(atk_top, bp[0]), side(def_top, bp[1])


def _judged_raid_ratio(conn, ctx, atk_top, def_top):
    """R1: the raid's party ratio as the field will weigh it - the parties'
    banners and both lords' edges through battle_math, no walls (a raid lays
    no siege) - spoken on the banner-ratio scale like _judged_ratio."""
    edge_a, _w = _judged_edge(conn, ctx, atk_top, False)
    edge_d, _walls = _judged_edge(conn, ctx, def_top, True)
    sa, sd = _raid_party_strengths(ctx, atk_top, def_top)
    if sa <= 0:
        return 0.0
    md = _judged_morale(conn, ctx, atk_top) - _judged_morale(conn, ctx, def_top)
    rep = battle_math("judgement", 0, sa, sd, edge_a, edge_d, morale_delta=md)
    return _ratio_of_margin(rep["power"] + rep["edge"] + rep.get("morale", 0.0))


def _judged_ratio(conn, ctx, atk_top, def_top, allies_a=(), allies_d=()):
    """The attacker's strength against the defender, as the battle will weigh
    it: banners (realm strengths, the muster takes the same shares of each),
    both hosts' edges through battle_math itself (its clamp on the edge
    difference included) and the defender's walls, then spoken back as the
    banner ratio that would give the same margin. With no edges and no walls
    it IS strength_a / strength_d, as before. `allies_a` / `allies_d`: the
    realm tops PROMISED to each side (the ambition's monthly re-judge only)."""
    exc_a = def_top if def_top in ctx.members(atk_top) else None
    exc_d = atk_top if atk_top in ctx.members(def_top) else None
    edge_a, _w = _judged_edge(conn, ctx, atk_top, False, exclude=exc_a)
    edge_d, walls = _judged_edge(conn, ctx, def_top, True, exclude=exc_d)
    sa, sd = _judged_banners(ctx, atk_top, def_top, allies_a, allies_d)
    md = _judged_morale(conn, ctx, atk_top) - _judged_morale(conn, ctx, def_top)
    rep = battle_math("judgement", 0, sa, sd, edge_a, edge_d, morale_delta=md)
    return _ratio_of_margin(rep["power"] + rep["edge"] + rep.get("morale", 0.0) - walls)


def _evaluate_realm(conn, ctx, atk_top, day_ord, events, wars=None, state=None):
    """Kings and dukes both take the field as their own belligerents — a
    duke's war is his duchy's war and his king sits it out (v1). Civil wars
    (same de-facto realm) are excluded outright.

    `state` is the war state the daily pass holds and will save (war-ambition
    P1): with it, a ruler whose roll passes but who is not yet fit to strike
    (a short chest, or a strength below his bar yet within reach) NURSES the
    war - an ambition is recorded - instead of forgetting it. Never loaded or
    saved here. Without it the week behaves as it always did."""
    if wars is None:
        wars = active_wars(conn)
    if len(wars) >= MAX_CONCURRENT_WARS:
        return
    busy_tops = _tops_at_war(wars)
    if atk_top in busy_tops or ctx.realm_top(atk_top) in busy_tops:
        return   # his banner, or his liege's, is already in the field

    # The war chest: sixty days of a projected host's bread and shoes.
    strength_a = ctx.strength(atk_top)
    if strength_a <= 0:
        return   # a realm with no men raises no banners (incl. probe ghosts)
    chest_need = war_chest_need(strength_a)
    # A short chest used to end the week here, so a ruler who wanted a war he
    # could not yet pay for never rolled for it at all (Argon, war-ambition
    # review 10-25, blocker: the ambition's birth was unreachable). It now
    # waits for the cause roll below: a passing roll with a short chest is an
    # ambition. Without the war state, or with an ambition already standing
    # (one a realm), a short chest still ends the week.
    chest_short = ctx.gold(atk_top) < chest_need
    amb_here = ambition_of(state, atk_top)
    if chest_short and (state is None or amb_here):
        return

    ruler_a = ctx.ruler_of(atk_top)
    if not ruler_a:
        return
    # The player's banners are never raised by the dice: his wars are made by
    # his chips alone (he can still be the TARGET below).
    p_id, _p_top = _player_war_top(conn, ctx)
    temper = ruler_a        # whose temper (appetite, cause weights) declares for this realm
    if p_id and ruler_a == p_id:
        # EXCEPT a child lord's realm: his REGENT declares as an AI ruler does, by the
        # regent's temper (regency_rule). No war is nursed for a ward (no ambition is kept
        # for the player's realm) and a short chest ends the week.
        try:
            from db import regency_rule
            temper = regency_rule.decider_for(conn, p_id)
        except Exception as exc:
            print(f"[war] regency read skipped: {exc}")
            temper = p_id
        if temper == p_id or chest_short:
            return
        state, amb_here = None, None
    min_ratio, p_mult = _appetite_of(conn, ctx, temper)
    if "_rk_state" not in ctx.__dict__:
        try:
            from db import realm_knowledge as _rk_p; ctx._rk_state = _rk_p._load(conn)
        except Exception: ctx._rk_state = {}
    sure_i = (((ctx._rk_state.get("p") or {}).get(temper) or {}).get("i") or {})
    w_cool = (state.get("warn_cooldowns") or {}) if isinstance(state, dict) else {}

    for def_top in _evaluators(conn):
        if def_top == atk_top:
            continue
        sf_only = False
        if def_top in busy_tops or ctx.realm_top(def_top) in busy_tops:
            if not _can_second_front(conn, ctx, def_top, busy_tops, wars): continue
            sf_only = True
        if ctx.realm_top(atk_top) == ctx.realm_top(def_top):
            continue   # no civil wars in v1
        if ctx.truce_between(atk_top, def_top):
            continue
        if int(w_cool.get(f"{atk_top}|{def_top}") or 0) > day_ord:
            continue
        if ctx.strength(def_top) <= 0:
            continue   # nothing to fight there — no wars on empty realms
        if amb_here and amb_here.get("target_top") == def_top:
            continue   # the war he is preparing is declared by the ambition's own door
        # H3: the margin the battle will give him, not the banner ratio.
        ratio = _judged_ratio(conn, ctx, atk_top, def_top)
        strength_f = strength_factor(ratio, min_ratio)
        reach = False
        if strength_f <= 0:
            # Below his bar but within reach of what drill, companies and allies
            # can bridge: the roll may pass, and then he only nurses the war.
            if state is None or amb_here or ratio < AMBITION_FLOOR_FRAC * min_ratio:
                continue
            strength_f = ambition_f(ratio, min_ratio)
            reach = True
            if strength_f <= 0:
                continue

        ruler_b = ctx.ruler_of(def_top)
        # R7 (user 10-28): a war wants a grievance - his opinion of the man
        # (smooth; a liked neighbour is never attacked, indifference halves
        # it), his esteem of the man's deeds and his fear of him. Replaced the
        # stepped hate_f (1.5 below -20, 0.25 above +20, else 1.0), under
        # which nearly every pair rolled at full weight (no opinion at all).
        # whose regard looks at the neighbour: the ruler's own - or, for a ward, his regent's
        rival = ruler_b in _rivals_of(conn, ctx).get(temper, ())
        grievance, regard_f = regard_factor(ctx, temper, ruler_b, rival)
        _ent = sure_i.get(def_top)
        preempt = (isinstance(_ent, dict) and _ent.get("level") == "sure"
                   and int(_ent.get("until_day") or 0) >= day_ord
                   and _ent.get("target_top") == atk_top)
        if preempt and grievance < GRIEVANCE_RIVAL_FLOOR:
            grievance = GRIEVANCE_RIVAL_FLOOR

        # M10: the church's word weighs on every declaration this pair
        # could make — the called holy war whets same-faith swords for
        # the cause; the Peace of God stills them against each other.
        rel_facts = _religion_facts(conn, day_ord)
        fa, fb = ctx.faith_of(atk_top), ctx.faith_of(def_top)
        if rel_facts.get("peace_faith") and fa and fa == fb \
                and fa == rel_facts["peace_faith"]:
            continue   # no sword of the faith against the faith
        # Realm Statecraft wave 3 (plan 3.3): the causes are TRIED in order of
        # their temperament-weighted p (keyed tiebreak), not sorted key order,
        # so when two causes pass the week's dice the one this ruler leans to
        # is the one he declares. Each cause keeps its own keyed roll.
        vals_a = _vals_of(conn, ctx, temper)
        ward_f = min(ward_deterrence(conn, ctx, ruler_a, ruler_b),
                     ward_deterrence(conn, ctx, temper, ruler_b))
        tries = []
        raid_f = None
        for cb_id in war_catalog.all_ids():
            if cb_id == "cb_independence" or (sf_only and cb_id not in _SECOND_FRONT_CBS):
                continue
            cb = war_catalog.get(cb_id)
            # Roll FIRST: p never depends on the openings, and validity is
            # the expensive part (border scans, claim walks). The outcome is
            # identical to valid-then-roll — just ~99% cheaper on quiet days.
            g = grievance
            if (cb_id == "cb_holy_war" and rel_facts.get("called_faith")
                    and fa == rel_facts["called_faith"]):
                g = max(g, GRIEVANCE_HOLY_CALLED)   # the pulpit outweighs a liking
            mult = g * regard_f * ward_f * (PREEMPT_MULT if preempt else 1.0)
            if cb_id in ("cb_holy_war", "cb_excommunicated"):
                from db import religion_catalog as rc
                tol = rc.tolerance(fa, fb) if fa and fb else 4
                mult *= 1.0 + (4 - tol) / 4.0
            if cb_id == "cb_holy_war":
                if rel_facts.get("called_faith") and fa == rel_facts["called_faith"]:
                    mult *= HOLY_CALL_MULT   # the pulpits have spoken (M10)
                mult *= holy_war_stagger(day_ord)
            mult *= cause_weight(cb_id, vals_a, rival)
            sf = strength_f
            if war_catalog.is_raid(cb_id):
                # R1: a raid is weighed party against party - his own riders
                # and his border county's against the neighbour's own men and
                # the raided county's (_judged_raid_ratio), not realm against
                # realm: the realm's vassals never ride a raid.
                if raid_f is None:
                    raid_f = strength_factor(
                        _judged_raid_ratio(conn, ctx, atk_top, def_top), min_ratio)
                sf = raid_f
            p = cb["base_p"] * sf * mult * p_mult
            if p <= 0:
                continue
            tries.append((-p, h01(f"war_cause|{atk_top}|{def_top}|{cb_id}|{day_ord}"),
                          cb_id, p))
        tries.sort()
        # A regent's war ruling that is IN (his model, asked off the tick the week the dice
        # first passed) is read before this week's dice: the cause he chose goes ahead even
        # where this week's die would not have passed again (ruler_mind).
        ruled = None
        if temper != ruler_a:
            try:
                from db import ruler_mind as _rm_w
                ruled = _rm_w.ruling_choice("declare_war", f"{atk_top}|{def_top}")
            except Exception:
                ruled = None
        for _ti, (_neg_p, _tie, cb_id, p) in enumerate(tries):
            cb = war_catalog.get(cb_id)
            roll = h01(f"war_declare|{atk_top}|{def_top}|{cb_id}|{day_ord}")
            if roll >= p and ruled != cb_id:
                continue
            openings = cb["valid"](conn, ctx, atk_top, def_top)
            if not openings:
                continue
            if temper != ruler_a and not (reach and not war_catalog.is_raid(cb_id)) \
                    and not chest_short:
                # THE WARD'S WAR IS DECIDED IN VIEW (user 11-05, ruler_mind): the server has
                # found a cause that passed its dice; the regent's MODEL chooses among the
                # server's top passing causes against this neighbour - or no war this week.
                cb_id, openings, stay = _regent_war_choice(
                    conn, ctx, temper, atk_top, def_top, day_ord, tries[_ti:], cb_id, p, openings)
                if stay:
                    return           # he holds his hand this week
            # Epic F1-B: pre-war siege readiness gate for non-raid conquests.
            if not war_catalog.is_raid(cb_id) and not reach and not chest_short:
                try:
                    from db import ruler_ai as _rai
                    _gt = openings[0].get("goal_title", "") if isinstance(openings[0], dict) else ""
                    if _gt and not _rai.siege_readiness_ok(
                            conn, ctx, atk_top, def_top, _gt, ctx.gold(atk_top), strength_a):
                        if state is None or amb_here:
                            continue
                        reach = True
                except Exception:
                    pass
            # R1: a raid's own party measure passed its p: the realm's reach
            # does not hold it back (a short chest still does).
            if (reach and not war_catalog.is_raid(cb_id)) or chest_short:
                # Not yet fit to strike: he keeps the war in mind (one ambition a realm)
                # - but never upon a house his own is bound to by marriage, nor upon an
                # ally: _ambition_month would end it at the next re-judge, and the
                # birth, the abandon and the birth again would loop every month,
                # keeping him from any other target (Argon, war-ambition P2 review).
                if _bound_or_allied(conn, ctx, atk_top, def_top, state):
                    break
                _ambition_born(conn, ctx, state, atk_top, def_top, cb_id, ruler_a,
                               vals_a, min_ratio, strength_a, chest_need, day_ord)
                return
            war_id = _declare_war(conn, ctx, cb_id, atk_top, def_top, openings[0],
                                  day_ord, events, state=state,
                                  raid=war_catalog.is_raid(cb_id))
            if temper != ruler_a:
                try:
                    from db import regency_rule
                    regency_rule.note_war(
                        conn, temper, war_id,
                        mind=("declare_war", f"{atk_top}|{def_top}"))
                except Exception as exc:
                    print(f"[war] regent's war line skipped: {exc}")
            else:
                try:
                    from db import ruler_mind
                    ruler_mind.note(
                        conn, ruler_a, "declare_war",
                        {"what": f"declared war upon {ctx.title_name(def_top)}",
                         "cause": war_catalog.get(cb_id).get("name") or cb_id,
                         "against": ruler_mind._name(conn, ruler_b)},
                        others=[ruler_b])
                except Exception as exc:
                    print(f"[war] ruler's war line skipped: {exc}")
            if amb_here:
                # He struck elsewhere: the host he was building is spent on that war.
                _ambition_end(state, atk_top, day_ord, "declared",
                              "struck at another realm", war=war_id)
            return war_id   # one realm declares at most one war per week


def _evaluate_private_vassal(conn, ctx, atk_top, day_ord, events, wars=None, state=None):
    """OI-3032: sworn AI vassals press cb_claim/cb_succession vs fellow vassals or cb_independence vs liege."""
    wars = active_wars(conn) if wars is None else wars
    busy_tops, liege, strength_a, ruler_a = _tops_at_war(wars), ctx._liege.get(atk_top), ctx.strength(atk_top), ctx.ruler_of(atk_top)
    if (not liege or atk_top in busy_tops or len(wars) >= MAX_CONCURRENT_WARS
            or sum(1 for w in wars if _det(w["detail"]).get("private")) >= MAX_CONCURRENT_PRIVATE_WARS
            or strength_a <= 0 or ctx.gold(atk_top) < war_chest_need(strength_a)
            or not ruler_a or ruler_a == _player_war_top(conn, ctx)[0]): return None
    try:
        from db import finance_engine as _fe_v, npc_debt
        ctx._judge_state = ctx.__dict__.get("_judge_state") or _fe_v._load_state(conn)
        if npc_debt.status_of(ctx._judge_state, atk_top) != npc_debt.SOLVENT: return None
    except Exception: pass
    min_ratio, p_mult = _appetite_of(conn, ctx, ruler_a)
    vals_a, rel_facts, w_cool = _vals_of(conn, ctx, ruler_a), _religion_facts(conn, day_ord), (state.get("warn_cooldowns") or {}) if isinstance(state, dict) else {}
    fellows, top_busy = sorted(t for t, l in ctx._liege.items() if l == liege and t != atk_top and not ctx.is_demesne(t)), ctx.realm_top(atk_top) in busy_tops
    for def_top in fellows + [liege]:
        is_indep = def_top == liege
        sf_only = False
        if def_top in busy_tops or (not is_indep and top_busy):
            if (not is_indep and top_busy) or def_top not in busy_tops or not _vulnerable_for_second_front(
                    conn, def_top, wars=wars, fin_state=ctx.__dict__.get("_judge_state")):
                continue
            sf_only = True
        if (ctx.truce_between(atk_top, def_top)
                or int(w_cool.get(f"{atk_top}|{def_top}") or 0) > day_ord or ctx.strength(def_top, exclude=atk_top if is_indep else None) <= 0): continue
        sf, ruler_b, fa, fb = strength_factor(_judged_ratio(conn, ctx, atk_top, def_top), min_ratio), ctx.ruler_of(def_top), ctx.faith_of(atk_top), ctx.faith_of(def_top)
        if sf <= 0 or not ruler_b or ruler_b == ruler_a or (rel_facts.get("peace_faith") and fa and fa == fb == rel_facts["peace_faith"]): continue
        rival = ruler_b in _rivals_of(conn, ctx).get(ruler_a, ())
        grievance, regard_f = regard_factor(ctx, ruler_a, ruler_b, rival)
        if is_indep:
            from db import religion_catalog as rc
            bad_faith = bool(fa and fb and fa != fb and rc.tolerance(fa, fb) <= war_catalog.TOL_HOSTILE)
            if not (ctx.opinion(ruler_a, ruler_b) <= INDEP_HOSTILE_OP or rival or bad_faith or ctx.ruler_excommunicated(def_top)): continue
            grievance = max(grievance, GRIEVANCE_INDIFFERENT)
        ward_f = ward_deterrence(conn, ctx, ruler_a, ruler_b)
        for cb_id in (("cb_independence",) if is_indep else ("cb_claim",) if sf_only else ("cb_claim", "cb_succession")):
            cb = war_catalog.get(cb_id)
            p = cb["base_p"] * sf * grievance * regard_f * ward_f * cause_weight(cb_id, vals_a, rival) * p_mult
            if p <= 0 or h01(f"war_declare|{atk_top}|{def_top}|{cb_id}|{day_ord}") >= p: continue
            openings = cb["valid"](conn, ctx, atk_top, def_top)
            if not openings: continue
            try:
                from db import ruler_ai as _rai
                _gt = openings[0].get("goal_title", "") if isinstance(openings[0], dict) else ""
                if _gt and not _rai.siege_readiness_ok(conn, ctx, atk_top, def_top, _gt, ctx.gold(atk_top), strength_a): continue
            except Exception: pass
            wid = _declare_war(conn, ctx, cb_id, atk_top, def_top, openings[0], day_ord, events, private=True, state=state, raid=False)
            if not is_indep: _bump_opinion(conn, ctx.ruler_of(liege), ruler_a, -10)
            try:
                from db import ruler_mind
                ruler_mind.note(conn, ruler_a, "declare_war", {"what": f"declared war upon {ctx.title_name(def_top)}", "cause": cb.get("name") or cb_id, "against": ruler_mind._name(conn, ruler_b)}, others=[ruler_b])
            except Exception: pass
            return wid
    return None


WAR_CHOICE_CAUSES = 3       # the causes a regent's model is shown (the server's top passing ones)
# A regent's war ruling (asked off the tick) is good until the NEXT weekly evaluation and a day
# over, and is spent once acted on: it answers the week it was asked for, never a later one
# (11-05: at 14 days a later week took a ruling where that week's own die had not passed).
WAR_RULING_DAYS = 8


def _rm_spend(ref):
    """A regent's war ruling is spent once acted on (held back or declared)."""
    try:
        from db import ruler_mind
        ruler_mind.spend("declare_war", ref)
    except Exception as exc:
        print(f"[war] war ruling not spent: {exc}")


def _regent_war_choice(conn, ctx, regent, atk_top, def_top, day_ord, rest, cb_id, p, openings):
    """The regent's war, decided in view (ruler_mind.choose). The server has found `cb_id`
    passing its dice with `openings` open; `rest` is the temper-ordered tries from that cause on.
    The options are the server's own top passing causes against this neighbour (each with its
    valid openings, its p as server_p) and 'none' - no war this week. The server's pick is the
    first cause, as ever; with no model (or out of budget) nothing changes.
    -> (cb_id, openings, stay): `stay` True when he holds his hand."""
    try:
        from db import ruler_mind
        found = [(cb_id, p, openings)]
        for _n, _t, cb2, p2 in rest[1:]:
            if len(found) >= WAR_CHOICE_CAUSES:
                break
            if h01(f"war_declare|{atk_top}|{def_top}|{cb2}|{day_ord}") >= p2:
                continue
            op2 = war_catalog.get(cb2)["valid"](conn, ctx, atk_top, def_top)
            if op2:
                found.append((cb2, p2, op2))
        target = ctx.title_name(def_top)
        # The ref is the PAIR, not the day: the model is asked off the tick, and next week's
        # evaluation (a different die) must still find this week's ruling (ruler_mind).
        ref = f"{atk_top}|{def_top}"
        opts = [{"id": c, "label": f"declare war upon {target} for {war_catalog.get(c).get('name') or c}",
                 "server_p": round(float(pp), 4)} for c, pp, _o in found]
        opts.append({"id": "none", "label": "no war this week", "server_p": 0.0})
        m = ruler_mind.choose(
            conn, regent, "declare_war", opts,
            {"realm": ctx.title_name(atk_top), "target": target,
             "regard": ruler_mind.regard_facts(conn, regent, ctx.ruler_of(def_top)),
             "strength_ratio": round(float(_judged_ratio(conn, ctx, atk_top, def_top)), 2),
             "chest_gold": int(ctx.gold(atk_top)), "deciding_for": "the child lord's realm"},
            ref=ref, server_pick=cb_id, ttl_days=WAR_RULING_DAYS)
        if m.get("held"):
            return cb_id, openings, True     # his model is being asked off the tick: next week
        if m["choice"] == "none":
            try:
                from db import regency_rule
                regency_rule.record(
                    conn, regent, f"held back from war upon {target} this week",
                    mind=("declare_war", ref))
            except Exception as exc:
                print(f"[war] regent's restraint not kept: {exc}")
            _rm_spend(ref)
            return cb_id, openings, True
        for c, _pp, o in found:
            if c == m["choice"]:
                _rm_spend(ref)
                return c, o, False
    except Exception as exc:
        print(f"[war] regent's war choice skipped: {exc}")
    return cb_id, openings, False


def _bound_or_allied(conn, ctx, top, target, wst=None):
    """Does a marriage or promise bind the two houses, or a pact stand between
    the realms (alliances.bond_between / allied; `wst`: the war state the pass
    holds)? Where it does, an ambition of one upon the other has no future."""
    try:
        from db import alliances
        return bool(alliances.bond_between(conn, top, target)
                    or alliances.allied(conn, top, target, ctx, wst))
    except Exception as exc:
        if conn is not None:
            print(f"[war] bond read skipped: {exc}")
        return False


def _declare_war(conn, ctx, cb_id, atk_top, def_top, opening, day_ord, events,
                 private=False, terms=None, state=None, raid=False):
    """The ONE writer of a WarNode. `private` (military options): a vassal's
    war inside his own realm — the liege sits it out, no kingdom border
    closes, the belligerent musters at the ordinary share. `terms`: the
    demands a player's sealed letter states; their presence makes the
    herald's delivery an ULTIMATUM the other court may yield to. `state`: the
    war state the daily pass holds in memory (not yet saved): the allies the
    attacker then calls are judged by it, not by the last saved copy.
    `raid` (world-titles R1): the ruler's own doors (_evaluate_realm, the
    ambition, player_declare) pass war_catalog.is_raid(cb_id); the war is
    then stamped detail.raid and runs as a raid for its whole life (_is_raid).
    A bare call (probe fixtures) and every war declared before wave 3 keep the
    full-war ledger: a war keeps the rules it was declared under."""
    war_id = f"war_{cb_id}_{atk_top}_{def_top}_{day_ord}"
    if _one(conn, "MATCH (w:WarNode {id: $id}) RETURN w.id", {"id": war_id}):
        return war_id
    cb = war_catalog.get(cb_id)
    fuse = 1 + int(h01(f"{war_id}|herald") * HERALD_DAYS_MAX) % HERALD_DAYS_MAX
    detail = {"delivery_day": day_ord + fuse,
              "atk_name": ctx.title_name(atk_top),
              "def_name": ctx.title_name(def_top),
              "goal_name": ctx.title_name(opening["goal_title"]),
              "cb_name": cb["name"],
              "private": bool(private)}
    if raid and cb.get("raid"):
        detail["raid"] = True
        # The raid's length is fixed at its sealing (keyed): five to eight
        # weeks from the declaration to the ride home.
        lo, hi = RAID_DAYS
        detail["raid_end_day"] = day_ord + lo + int(
            h01(f"{war_id}|raid_days") * (hi - lo + 1))
    if terms:
        detail["ultimatum"] = True
        detail["terms"] = [str(t) for t in terms]
    if cb["holy"]:
        # Faiths pinned at declaration: the defender's state faith is
        # rewritten by victory, so settlement can't re-derive it later.
        detail["atk_faith"] = ctx.faith_of(atk_top)
        detail["def_faith"] = ctx.faith_of(def_top)
    # LOD (M4): a war touching the player's realm is Tier A — its hosts
    # march on the real map. Everything else stays a ledger abstraction.
    tier = "B"
    try:
        prow = _one(conn, "MATCH (p:Character) WHERE 'Player' IN p.roles "
                          "RETURN p.id LIMIT 1")
        if prow:
            p_top = ctx.realm_of_character(prow[0])
            if p_top and p_top in (ctx.realm_top(atk_top),
                                   ctx.realm_top(def_top)):
                tier = "A"
            # The lord's OWN war (he rules a belligerent title) is always
            # witnessable — a private war inside his realm included.
            if prow[0] in (ctx.ruler_of(atk_top), ctx.ruler_of(def_top)):
                tier = "A"
    except Exception:
        pass
    conn.execute(
        "CREATE (w:WarNode {id: $id, cb: $cb, attacker_title: $atk, "
        "defender_title: $def, goal_title: $goal, claimant_cid: $cl, "
        "started_day: $d, ended_day: 0, status: 'herald', outcome: '', "
        "score: 0, tier: $tier, holy: $holy, detail: $det, private: $priv})",
        {"id": war_id, "cb": cb_id, "atk": atk_top, "def": def_top,
         "goal": opening["goal_title"], "cl": opening.get("claimant_cid") or "",
         "d": day_ord, "tier": tier, "holy": bool(cb["holy"]),
         "det": json.dumps(detail), "priv": bool(private)})

    if cb["holy"]:
        _write_holy_slot(conn, war_id, ctx.faith_of(atk_top),
                         ctx.faith_of(def_top), day_ord)
    # M5: the liege calls his banners the day he seals the declaration.
    _send_summons(conn, {"id": war_id, "tier": tier,
                         "detail": json.dumps(detail),
                         "started_day": day_ord,
                         "attacker_title": atk_top,
                         "defender_title": def_top}, day_ord, "declare")
    # Realm Statecraft 1.7: war is a deed - the wronged and the glad hear
    # of it (one hook; never breaks the declaration).
    try:
        from db import war_deeds
        war_deeds.record_declaration(conn, ctx, war_id)
    except Exception as exc:
        print(f"[war] declaration deed skipped: {exc}")
    # Realm Statecraft 3.2: a war between two allied houses ends their pact;
    # the AI attacker then calls his strongest unconflicted allies (instruments
    # sent after the WarNode is written - no war transaction is open here).
    try:
        from db import alliances
        alliances.on_declare(conn, war_id, atk_top, def_top, day_ord)
        # R1: a raid is no war to call friends to (join_side refuses them).
        # OI-3032: fellow-vassal private wars stay internal (independence allows allies).
        if not detail.get("raid") and (not detail.get("private") or cb_id == "cb_independence"):
            alliances.ai_calls(conn, {"id": war_id, "attacker_title": atk_top,
                                      "defender_title": def_top,
                                      "status": "herald", "detail": json.dumps(detail)},
                               "attacker", day_ord, state)
    except Exception as exc:
        print(f"[war] declaration calls skipped: {exc}")
    # C6b Part 5: kin of either house abroad at the other's court are held
    # (a ruling consort in good standing is not).
    try:
        from db import kin_abroad
        kin_abroad.on_war_declared(conn, atk_top, def_top, day_ord, war_id)
    except Exception as exc:
        print(f"[war] kin abroad hostages skipped: {exc}")
    return war_id


# ---------------------------------------------------------------------------
# War ambition (war-ambition P1; plans/war-ambition.md, Revisions 1-2): a ruler
# who sees a war he is not yet fit to fight NURSES it, then strikes when ready.
#
# One store: state["ambitions"][attacker_top] = {target_top, cause, since,
# stage, stage_since, chest_goal_d, host_goal, sought, signs, why, ruler, ...},
# in the war state daily_pass loads and saves (never loaded or saved here). At
# most one a realm, never the player's. BORN in _evaluate_realm (the same
# cause roll that would have declared); RE-JUDGED once a game month; ENDS on
# the death conditions in _ambition_month. Every roll is keyed (no random);
# the monthly step runs on a day fixed per realm, so a month played day by
# day equals a jump (the daily pass replays every day).
# Hooks for later phases: promised_allies (P2), `sought` / `signs` (P2/P3),
# ambition_of / ambition_goals / stage_words (P3/P4 and ruler_ai).
# ---------------------------------------------------------------------------

AMBITION_FLOOR_FRAC = 0.5      # within reach: from this share of his bar up (drill, companies and allies can bridge the rest)
AMBITION_F_MAX = 0.25          # the birth roll's strength term at his very bar (a declaring ruler's runs 0..1.2)
AMBITION_STAGES = ("chest", "host", "friends", "ready")
AMBITION_PATIENCE_MIN = 6      # months without closing the gap, the least patient ...
AMBITION_PATIENCE_MAX = 24     # ... and the most
AMBITION_PROGRESS_EPS = 0.02   # a gap must shrink this much to count as closing
AMBITION_LOG_KEEP = 300
CAMPAIGN_SEASON = (4, 5, 6, 7, 8, 9)    # the months a host takes the field


def war_chest_need(strength):
    """Sixty days of a projected host's bread and shoes for a realm of
    `strength` banners: the chest a declaration asks for (the same sum
    ruler_ai.war_chest_of keeps back)."""
    return int(strength * HOST_COMMIT_FRAC / 100.0
               * WAR_CHEST_UPKEEP * WAR_CHEST_DAYS) + 1


def ambition_f(ratio, min_ratio):
    """The strength term of the BIRTH roll for a ruler whose judged `ratio` is
    below his bar `min_ratio` but at least AMBITION_FLOOR_FRAC of it: 0 at the
    floor, AMBITION_F_MAX at the bar. 0 outside that band. Pure."""
    floor = AMBITION_FLOOR_FRAC * float(min_ratio)
    if min_ratio <= 0 or ratio < floor or ratio >= min_ratio:
        return 0.0
    return AMBITION_F_MAX * (float(ratio) - floor) / (float(min_ratio) - floor)


def _clamp01(x):
    return max(0.0, min(1.0, float(x)))


def ambition_patience(vals):
    """Months an ambition may go without the gap closing before the ruler
    gives it up: 12 for an even temper, up to 24 for the rational and
    unbold, down to 6 for the bold and unreasoning. Pure."""
    v = vals or {}
    m = 12.0 + 0.12 * float(v.get("rationality", 0)) - 0.12 * float(v.get("boldness", 0))
    return int(round(max(AMBITION_PATIENCE_MIN, min(AMBITION_PATIENCE_MAX, m))))


def ready_p(vals, month):
    """The chance, in a month he is ready, that the ruler declares: in the
    campaigning season (April-September) most do and the bold nearly always;
    out of it only the bold ride, the cautious wait for spring. Pure."""
    b = float((vals or {}).get("boldness", 0)) / 100.0
    if month in CAMPAIGN_SEASON:
        return _clamp01(0.6 + 0.35 * b)
    return _clamp01(0.5 * b)


def heir_takes_p(vals):
    """The chance that a dead ruler's heir takes up the war his father was
    nursing: the ambitious and bold do, the gentle less. Pure."""
    v = vals or {}
    p = (0.5 + 0.3 * float(v.get("ambition", 0)) / 100.0
         + 0.2 * float(v.get("boldness", 0)) / 100.0
         - 0.1 * float(v.get("compassion", 0)) / 100.0)
    return max(0.1, min(0.9, p))


def ambition_chest_goal(strength_a, ratio_with, min_ratio):
    """The war chest the war needs: sixty days of the host it asks for. When
    his judged ratio (allies counted) is short of his bar he must raise more
    men by the same factor, and feed them. Pure."""
    safe = max(float(ratio_with), AMBITION_FLOOR_FRAC * float(min_ratio), 1e-6)
    return war_chest_need(float(strength_a) * max(1.0, float(min_ratio) / safe))


def ambition_gaps(chest_have, chest_goal, ratio_with, min_ratio, vals):
    """{"chest", "host", "friends"} in 0..1, each the share of its need still
    open. The strength deficit (ratio_with under the bar, 1.0 at the floor of
    reach) is split between raising his own men and finding friends by the
    ruler's temper: the rational and unbold lean on friends, the bold on their
    own banners. Pure."""
    g_chest = 0.0
    if chest_goal > 0:
        g_chest = _clamp01((float(chest_goal) - float(chest_have)) / float(chest_goal))
    d = max(0.0, 1.0 - float(ratio_with) / float(min_ratio)) if min_ratio > 0 else 0.0
    g_str = min(1.0, d / AMBITION_FLOOR_FRAC)
    v = vals or {}
    share_f = max(0.25, min(0.75, 0.5 + (float(v.get("rationality", 0))
                                         - float(v.get("boldness", 0))) / 400.0))
    return {"chest": g_chest, "host": g_str * (1.0 - share_f), "friends": g_str * share_f}


def ambition_stage(gaps):
    """The BIGGEST open gap names the stage (ties: chest, host, friends); no
    gap open is "ready". Pure."""
    if all(float(gaps.get(k, 0.0)) <= 0.0 for k in ("chest", "host", "friends")):
        return "ready"
    best = "chest"
    for k in ("host", "friends"):
        if float(gaps.get(k, 0.0)) > float(gaps.get(best, 0.0)):
            best = k
    return best


# Where the plan stands, in words and never numbers (P4's prompts read these;
# the orchestrator vets them before any prompt does): 3 plain-fact variants a
# stage, dealt by a key so no ruler's line is everyone's.
_STAGE_WORDS = {
    "chest": ("the chest is not yet full enough to feed a host through a season",
              "he is still laying coin by for the war, and his works wait on it",
              "the treasury must grow before he can afford to march"),
    "host": ("the levy is at drill and the host is not yet strong enough",
             "he is raising men, and the muster is still too thin for the war",
             "his banners are too few yet, and he is gathering more"),
    "friends": ("he is seeking friends who will stand with him against his foe",
                "his envoys ride to win allies before he strikes",
                "he cannot win it alone, and is looking for those who will join him"),
    "ready": ("he is ready and awaits the season to march",
              "the chest is full, the host is strong, and he waits only for his moment",
              "all is prepared, and he chooses his day"),
}


def stage_words(stage, key=""):
    """Where an ambition stands, as one plain phrase with no number (read-only
    hook for the prompts and the Rulers window). `key` picks among the stage's
    variants deterministically. '' for an unknown stage."""
    opts = _STAGE_WORDS.get(stage)
    if not opts:
        return ""
    return opts[zlib.crc32(f"stage_words|{stage}|{key}".encode()) % len(opts)]


def _ambition_copy(a):
    out = dict(a)
    for k in ("why", "sought"):
        if isinstance(out.get(k), list):
            out[k] = list(out[k])
    if isinstance(out.get("signs"), dict):
        out["signs"] = dict(out["signs"])
    return out


def ambition_of(state, top):
    """A COPY of the ambition `top` is nursing (see the section header), or
    None: the read hook for P3 (sensing) and P4 (prompts). Pure; no writes."""
    a = ((state or {}).get("ambitions") or {}).get(top) if isinstance(state, dict) else None
    return _ambition_copy(a) if isinstance(a, dict) else None


def ambition_goals(state):
    """{realm top: chest_goal_d} of every standing ambition: what ruler_ai
    keeps back (reserve_of's chest term) so his works wait on the war. Pure."""
    out = {}
    if not isinstance(state, dict):
        return out
    for top, a in sorted((state.get("ambitions") or {}).items()):
        if isinstance(a, dict) and int(a.get("chest_goal_d") or 0) > 0:
            out[top] = int(a["chest_goal_d"])
    return out


def promised_allies(conn, state, atk_top, def_top):
    """([realm tops promised to the attacker], [realm tops promised to the
    defender]): the unconflicted allies the monthly re-judge counts (at most
    AI_CALL_MAX a side, weighted COMMIT_ALLY / HOST_COMMIT_FRAC in
    _judged_ratio). The attacker's are his pacts - the war-pacts struck against
    this very target (alliances, war-ambition P2) and any ordinary alliance - the
    defender's his own allies, by the same standing rule (alliances.promised_to:
    not of the other side's realm, not allied to both). `state` is the war
    state the pass holds, so a pact resting on an ambition born this pass reads
    true. Never raises: a world with no alliance store promises nothing."""
    if conn is None:
        return [], []
    try:
        from db import alliances
        return (alliances.promised_to(conn, atk_top, def_top, state),
                alliances.promised_to(conn, def_top, atk_top, state))
    except Exception as exc:
        print(f"[war] promised allies unread: {exc}")
        return [], []


def _ambition_signs(conn, ctx, top, amb, j):
    """Fold into the ambition record what its preparer is DOING, for P3's
    sensing and P4's prompts (war-ambition P2): `sought` - the lords his
    envoys were sent to (alliances' store) - and `signs`, plain data:
    {"chest": the share of the war chest laid by (0..1), "drill": the drill
    level, "companies": how many, "envoys": the lords sought, "arms_bought":
    crates of arms bought for this war}. The host's figures are ruler_ai's own
    record in the finance state the pass already holds (ctx._judge_state);
    this pass is the only writer of the war state, so the record is folded
    here and never written from the finance month."""
    fin = ctx.__dict__.get("_judge_state") or {}
    rm = (((fin.get("ruler_ai") or {}).get("rulers") or {}).get(top)) or {}
    ws = rm.get("war_signs") or {}
    sought = []
    try:
        from db import alliances
        sought = alliances.sought_of(conn, top, amb.get("target_top") or "")
    except Exception:
        pass
    goal = float(j.get("chest_goal") or 0)
    share = _clamp01(float(j.get("chest_have") or 0) / goal) if goal > 0 else 1.0
    amb["sought"] = list(sought)
    amb["signs"] = {"chest": round(share, 2), "drill": str(ws.get("drill") or "none"),
                    "companies": int(ws.get("companies") or 0), "envoys": list(sought),
                    "arms_bought": int(ws.get("arms_bought") or 0)}


def _ambition_log(state, day_ord, kind, top, amb, **extra):
    """One line in the capped state["ambition_log"] (the balance sim diffs it
    into events.jsonl the way it does npc_ai_log)."""
    log = state.setdefault("ambition_log", [])
    rec = {"d": int(day_ord), "kind": kind, "top": top,
           "target": amb.get("target_top", ""), "cause": amb.get("cause", ""),
           "stage": amb.get("stage", "")}
    rec.update(extra)
    log.append(rec)
    del log[:-AMBITION_LOG_KEEP]


def _ambition_end(state, top, day_ord, outcome, why, **extra):
    """Close `top`'s ambition: outcome 'declared' (the war was made) or
    'abandoned'. Logged with the months it lasted. No-op when none stands."""
    amb = (state.get("ambitions") or {}).pop(top, None)
    if amb is None:
        return None
    _ambition_log(state, day_ord, outcome, top, amb, why=why,
                  days=int(day_ord) - int(amb.get("since") or day_ord), **extra)
    return amb


def _ambition_day(top):
    """The day of the month (1..28) a realm's ambition is re-judged on."""
    return 1 + zlib.crc32(f"ambition_day|{top}".encode()) % 28


def _ambition_judge(conn, ctx, state, top, target, vals, min_ratio, strength_a):
    """Read the war as it stands today: judged ratio alone and with promised
    allies, the chest against the goal, the gaps and the stage."""
    pa, pd = promised_allies(conn, state, top, target)
    pa = [x for x in pa if x not in (top, target)]
    pd = [x for x in pd if x not in (top, target)]
    ratio_own = _judged_ratio(conn, ctx, top, target)
    ratio_with = _judged_ratio(conn, ctx, top, target, pa, pd) if (pa or pd) else ratio_own
    goal = ambition_chest_goal(strength_a, ratio_with, min_ratio)
    have = ctx.gold(top)
    gaps = ambition_gaps(have, goal, ratio_with, min_ratio, vals)
    safe = max(ratio_with, AMBITION_FLOOR_FRAC * min_ratio, 1e-6)
    return {"ratio_own": ratio_own, "ratio_with": ratio_with, "chest_have": have,
            "chest_goal": goal, "host_goal": int(strength_a * max(1.0, min_ratio / safe)),
            "gaps": gaps, "gap": sum(gaps.values()), "stage": ambition_stage(gaps)}


def _ambition_born(conn, ctx, state, top, target, cb_id, ruler, vals, min_ratio,
                   strength_a, chest_need, day_ord):
    """Record the ambition of `top` against `target` (the cause roll passed
    but he is not fit to strike). One a realm: no-op when one stands."""
    if state is None or top in (state.get("ambitions") or {}):
        return None
    d = _date_cls.fromordinal(day_ord)
    m_idx = d.year * 12 + d.month
    j = _ambition_judge(conn, ctx, state, top, target, vals, min_ratio, strength_a)
    why = []
    if j["ratio_with"] < min_ratio:
        why.append("host")
    if j["chest_have"] < chest_need:
        why.append("chest")
    amb = {"target_top": target, "cause": cb_id, "since": int(day_ord),
           "stage": j["stage"], "stage_since": int(day_ord),
           "chest_goal_d": int(j["chest_goal"]), "host_goal": int(j["host_goal"]),
           "sought": [], "signs": {}, "why": why, "ruler": ruler,
           "judged_m": m_idx, "best_gap": round(j["gap"], 4), "progress_m": m_idx,
           "patience_m": ambition_patience(vals)}
    state.setdefault("ambitions", {})[top] = amb
    _ambition_log(state, day_ord, "born", top, amb, why=list(why))
    return amb


def _ambition_pass(conn, state, day_ord, events, ctx=None):
    """Step 6 of the day: re-judge every ambition whose realm-fixed day of
    the month has come and that has not been judged this month."""
    ambs = state.get("ambitions") or {}
    if not ambs:
        return
    d = _date_cls.fromordinal(day_ord)
    m_idx = d.year * 12 + d.month
    due = [t for t in sorted(ambs)
           if int(ambs[t].get("judged_m") or 0) < m_idx and d.day >= _ambition_day(t)]
    if not due:
        return
    if ctx is None or getattr(ctx, "day_ord", None) != day_ord:
        ctx = WarContext(conn, day_ord)
    for top in due:
        _ambition_month(conn, ctx, state, top, ambs[top], day_ord, m_idx, events,
                        active_wars(conn))


def _ambition_month(conn, ctx, state, top, amb, day_ord, m_idx, events, wars):
    """One realm's monthly re-judge. The ends first (Revision 1 items 6 and
    9), then the judgement, the stage, the patience, and - at "ready" - the
    declaration through the one door."""
    amb["judged_m"] = m_idx
    target = amb.get("target_top") or ""
    ruler = ctx.ruler_of(top)

    def end(why, **extra):
        _ambition_end(state, top, day_ord, "abandoned", why, **extra)

    p_id, _p_top = _player_war_top(conn, ctx)
    if p_id and ruler == p_id:
        return end("the lord's own banner")        # never the player's
    if not ruler:
        return                                      # no holder yet: the ambition waits for an heir
    if not target or ctx.realm_top(top) == ctx.realm_top(target):
        return end("one liege")                     # no civil wars
    if not ctx.counties(target):
        return end("the target holds no land")
    try:
        from db import alliances
        if alliances.bond_between(conn, top, target):
            return end("a marriage binds the houses")
        if alliances.allied(conn, top, target, ctx, state):
            return end("the target is his ally")
    except Exception:
        pass
    fin = ctx.__dict__.get("_judge_state")
    if fin is None:
        from db import finance_engine as _fe
        fin = ctx._judge_state = _fe._load_state(conn)
    try:
        from db import npc_debt
        if npc_debt.status_of(fin, top) != npc_debt.SOLVENT \
                or npc_debt.arrears_owed(fin, ruler) > 0:
            return end("in arrears or debt")
    except Exception:
        pass
    vals = _vals_of(conn, ctx, ruler)
    prev = amb.get("ruler") or ""
    new_heir = bool(prev) and prev != ruler
    if new_heir:
        # The ruler is dead and his heir sits: he re-judges the war by his own temper.
        if h01(f"ambition_heir|{top}|{target}|{ruler}") >= heir_takes_p(vals):
            return end("the heir let it lie", heir=ruler)
    cb = war_catalog.get(amb.get("cause") or "")
    openings = cb["valid"](conn, ctx, top, target) if cb else []
    if not openings:
        return end("the cause lapsed")
    if ctx.truce_between(top, target):
        return end("a truce")
    rel_facts = _religion_facts(conn, day_ord)
    fa, fb = ctx.faith_of(top), ctx.faith_of(target)
    if rel_facts.get("peace_faith") and fa and fa == fb == rel_facts["peace_faith"]:
        return end("the faiths are at peace")
    if new_heir:
        # He takes it up: a fresh patience of his own, and the court remembers.
        amb["best_gap"] = 9.0
        amb["progress_m"] = m_idx
        _ambition_log(state, day_ord, "heir", top, amb, heir=ruler)
        _ambition_taken_up_deed(conn, ctx, top, target, amb, ruler, day_ord)
    amb["ruler"] = ruler
    busy = _tops_at_war(wars)
    if top in busy or ctx.realm_top(top) in busy:
        return                                      # his host is in the field already: the plan waits

    strength_a = ctx.strength(top)
    min_ratio, _pm = _appetite_of(conn, ctx, ruler)
    j = _ambition_judge(conn, ctx, state, top, target, vals, min_ratio, strength_a)
    amb["chest_goal_d"] = int(j["chest_goal"])
    amb["host_goal"] = int(j["host_goal"])
    _ambition_signs(conn, ctx, top, amb, j)
    amb["patience_m"] = ambition_patience(vals)
    if j["stage"] == "ready" or j["gap"] < float(amb.get("best_gap", 9.0)) - AMBITION_PROGRESS_EPS:
        amb["best_gap"] = round(min(float(amb.get("best_gap", 9.0)), j["gap"]), 4)
        amb["progress_m"] = m_idx
    elif m_idx - int(amb.get("progress_m") or m_idx) >= amb["patience_m"]:
        return end("patience ran out", months=m_idx - int(amb.get("progress_m") or m_idx))
    if j["stage"] != amb.get("stage"):
        _ambition_log(state, day_ord, "stage", top, amb, to=j["stage"])
        amb["stage"] = j["stage"]
        amb["stage_since"] = int(day_ord)
    if j["stage"] != "ready":
        return

    # Ready: he waits his moment (bold soon, cautious for the campaigning
    # season), then declares through the one door - the allies are called as ever.
    if len(wars) >= MAX_CONCURRENT_WARS or ((target in busy or ctx.realm_top(target) in busy) and not (
            amb.get("cause") in _SECOND_FRONT_CBS and _can_second_front(conn, ctx, target, busy, wars, fin))):
        return
    if ctx.gold(top) < war_chest_need(strength_a):
        return
    month = _date_cls.fromordinal(day_ord).month
    rp = min(1.0, ready_p(vals, month) + (0.45 if int(amb.get("defied_day") or 0) > 0 else 0.0))
    if h01(f"ambition_ready|{top}|{target}|{m_idx}") >= rp:
        return
    war_id = _declare_war(conn, ctx, amb["cause"], top, target, openings[0],
                          day_ord, events, state=state,
                          raid=war_catalog.is_raid(amb["cause"]))
    _ambition_end(state, top, day_ord, "declared", "ready", war=war_id)


def abandon_ambition(conn, attacker_top, reason, day_ord, *, cooldown_days=365):
    state = _load_state(conn)
    amb = _ambition_end(state, attacker_top, int(day_ord), "abandoned", str(reason or "warned"))
    if not amb:
        return False
    if amb.get("target_top") and int(cooldown_days or 0) > 0:
        state.setdefault("warn_cooldowns", {})[f"{attacker_top}|{amb['target_top']}"] = int(day_ord) + int(cooldown_days)
    _save_state(conn, state)
    return True

def boost_ambition_defiance(conn, attacker_top, day_ord):
    state = _load_state(conn)
    amb = (state.get("ambitions") or {}).get(attacker_top)
    if isinstance(amb, dict):
        amb["defied_day"] = int(day_ord)
        _save_state(conn, state)

def judged_ratio_for(conn, atk_top, def_top, day_ord):
    return float(_judged_ratio(conn, WarContext(conn, int(day_ord)), atk_top, def_top))


def _ambition_taken_up_deed(conn, ctx, top, target, amb, heir, day_ord=None):
    """The heir who takes up his father's war is remembered for it (deed kind
    `ambition_taken_up`, a statecraft deed that SHOWS Loyal). PRIVATE, and
    witnessed by the heir's sitting council (so the esteem move fires for those
    who heard him take the oath up); its fact is the cause in the heralds'
    words, never the raw `cb_*` id. `day_ord`: the SIMULATED day, so the minute
    and year are those of the day the heir sat, not the landing date of a
    multi-day jump. Never breaks the ambition: a failed record prints and
    returns None."""
    try:
        from db import deeds
        cause = str(amb.get("cause") or "")
        cb = war_catalog.CBS.get(cause) if cause else None
        words = str((cb or {}).get("name") or "").replace(",", " ").strip()
        council = [r[0] for r in _rows(
            conn, "MATCH (c:Character) WHERE coalesce(c.council_of, '') = $h "
                  "AND coalesce(c.is_dead, false) = false RETURN c.id ORDER BY c.id",
            {"h": heir})]
        extra = {}
        if day_ord is not None:
            extra = {"minute": int(day_ord) * 1440,
                     "since_year": _date_cls.fromordinal(int(day_ord)).year}
        return deeds.record(
            conn, "ambition_taken_up", heir, victim_id="", crime_key="",
            facts=[words] if words else [],
            witnesses=[c for c in council if c != heir],
            deed_id="deed_ambition_taken_up_" + deeds.h(f"{top}|{target}|{heir}"),
            ref_id=f"ambition|{top}|{target}", **extra)
    except Exception as exc:
        print(f"[war] ambition deed skipped: {exc}")
        return None


ULTIMATUM_YIELD_RATIO = 3.0     # below this a court never yields unfought
ULTIMATUM_YIELD_P = 0.6         # keyed chance at 3:1 ...
ULTIMATUM_YIELD_P_CRUSHING = 0.9  # ... and at 5:1


def _ultimatum_yields(conn, war, day_ord):
    """Does the other court give way to a sealed ultimatum at delivery? A
    keyed roll on the strength ratio alone — never below 3:1, and never for
    an AI-declared war (only a player's letter states terms)."""
    try:
        ctx = WarContext(conn, day_ord)
        ratio = ctx.strength(war["attacker_title"]) / max(
            1, ctx.strength(war["defender_title"]))
        ruler = ctx.ruler_of(war["defender_title"])
    except Exception:
        return False
    if ratio < ULTIMATUM_YIELD_RATIO:
        return False
    p = ULTIMATUM_YIELD_P_CRUSHING if ratio >= 5.0 else ULTIMATUM_YIELD_P
    p *= _yield_temper(conn, ruler)
    return h01(f"answer|{war['id']}") < p


def _yield_temper(conn, ruler_cid):
    """A bold or honourable lord yields less, a craven one more."""
    if not ruler_cid:
        return 1.0
    try:
        from db import temperament
        v = temperament.values_of(conn, ruler_cid)
        k = 1.0 - (v["boldness"] + v["honour"]) / 250.0
        return max(0.2, min(1.5, k))
    except Exception:
        return 1.0


def _instrument_effect(conn, war, kind, day_ord, events, state=None):
    """The legal gate: a war instrument takes effect when DELIVERED. In M1
    the herald is a keyed fuse; from M5 a sealed ltr_ item lands here too.
    `state`: the war state the daily pass holds in memory, for the defender's
    calls to read its ambitions by (see _declare_war)."""
    if kind == "declaration" and war["status"] == "herald":
        det = _det(war["detail"])
        conn.execute("MATCH (w:WarNode {id: $id}) SET w.status = 'raging'",
                     {"id": war["id"]})
        if det.get("ultimatum") and _ultimatum_yields(conn, war, day_ord):
            # Military options: the lord's sealed demands were read aloud
            # and the other court gave way without a blow. The war closes
            # through the ordinary peace door with the attacker's terms —
            # the same ops a won war would apply — and leaves its truce.
            war = dict(war)
            war["status"] = "raging"
            # F4: only a YIELDED ultimatum closes on the sealed terms; a
            # refused one fought as a raid ends on raid_terms.
            det["ultimatum_yielded"] = True
            war["detail"] = json.dumps(det)
            conn.execute("MATCH (w:WarNode {id: $id}) SET w.detail = $d",
                         {"id": war["id"], "d": war["detail"]})
            _make_peace(conn, war, "attacker", day_ord, events)
            _mint_event(
                conn, war, "war_yielded", day_ord,
                f"The herald of {det.get('atk_name', 'a lord')} read his "
                f"demands at {det.get('def_name', 'the other court')}, and "
                f"they were granted without a blow.")
            return
        if det.get("raid"):
            # R1: a raid, not a war of conquest - the news says so.
            _decl_text = (
                f"Word came to {det.get('def_name', 'the court')} that "
                f"{det.get('atk_name', 'a neighbour')} is raiding over the "
                f"border into {det.get('goal_name', 'their lands')}.")
        else:
            _decl_text = (
                f"The herald of {det.get('atk_name', 'a foreign court')} was "
                f"heard at {det.get('def_name', 'the enemy court')}: war, "
                f"over {det.get('cb_name', 'an old grievance')}.")
        _mint_event(conn, war, "war_declared", day_ord, _decl_text)
        # Kin abroad write home of the war (user 11-04). Never breaks the war.
        try:
            kin_write_war_news(conn, war, det, day_ord, _decl_text)
        except Exception as exc:
            print(f"[war] kin war word skipped: {exc}")
        # Realm Statecraft 3.2 (Argon F9): the defender's AI leader calls his
        # allies only NOW - after the ultimatum check above could end the war
        # unfought. Instruments sent post-commit, never inside a transaction.
        # R1: no friend is called to a raid.
        try:
            if not det.get("raid") and (not det.get("private") or war.get("cb") == "cb_independence"):
                from db import alliances
                alliances.ai_calls(conn, war, "defender", day_ord, state)
        except Exception as exc:
            print(f"[war] defender calls skipped: {exc}")
        # M5: a defending realm learns of the war NOW — its summons rides.
        _send_summons(conn, war, day_ord, "delivery")
        _send_defender_notice(conn, war, day_ord)


# ---------------------------------------------------------------------------
# M5: the summons. When a Tier-A war touches the player's realm, his liege's
# call arrives as a SEALED INSTRUMENT on the real post. His county's banners
# never auto-roll — they march, stay, or are bought off by HIS answer.
# ---------------------------------------------------------------------------

def _player_and_titles(conn):
    prow = _one(conn, "MATCH (p:Character) WHERE 'Player' IN p.roles "
                      "RETURN p.id LIMIT 1")
    if not prow:
        return None, []
    pid = prow[0]
    tids = sorted(r[0] for r in _rows(
        conn, "MATCH (c:Character {id: $c})-[:HOLDS_TITLE]->(t:TitleNode) "
              "RETURN t.id", {"c": pid}))
    return pid, tids


def _bump_opinion(conn, a_cid, b_cid, delta):
    """a's opinion OF b moves by delta (edge created at delta if absent)."""
    if not a_cid or not b_cid or a_cid == b_cid:
        return
    row = _one(conn, "MATCH (a:Character {id: $a})-[o:OPINION_OF]->"
                     "(b:Character {id: $b}) RETURN o.score",
               {"a": a_cid, "b": b_cid})
    if row is None:
        conn.execute("MATCH (a:Character {id: $a}), (b:Character {id: $b}) "
                     "CREATE (a)-[:OPINION_OF {score: $s}]->(b)",
                     {"a": a_cid, "b": b_cid, "s": int(delta)})
    else:
        s = max(-100, min(100, int(row[0] or 0) + int(delta)))
        conn.execute("MATCH (a:Character {id: $a})-[o:OPINION_OF]->"
                     "(b:Character {id: $b}) SET o.score = $s",
                     {"a": a_cid, "b": b_cid, "s": s})


def _will_war_thread(conn, tkey, day_ord):
    """Pin a muster/homecoming arc at the player's own fort (war epic M5).
    Cast the marshal (or steward) and a soldier to carry it; degrade to
    silence if the hall is too thin. Idempotent — create_willed_thread
    check-before-creates on a deterministic id."""
    try:
        from db import drama_engine as dr
        from db.household_generator import _fort_around, role_key_of
        import datetime as _dt
        prow = _one(conn, "MATCH (p:Character) WHERE 'Player' IN p.roles "
                          "RETURN p.id LIMIT 1")
        if not prow:
            return None
        pid = prow[0]
        # The muster stages at the player's SEAT, not wherever he happens to
        # stand — and the player's LOCATED_IN is runtime state (an in-memory
        # room map), absent from the graph headlessly. Resolve via his held
        # county's fortification; fall back to _fort_around for live play.
        fort = None
        seat = _one(conn,
                    "MATCH (c:Character {id: $c})-[:HOLDS_TITLE]->"
                    "(t:TitleNode)-[:CAPITAL_LOCATION]->(l:LocationNode) "
                    "WHERE l.type = 'County' RETURN l.id ORDER BY t.id LIMIT 1",
                    {"c": pid})
        if seat:
            frow = _one(conn, "MATCH (co:LocationNode {id: $c})-[:CONTAINS]->"
                              "(f:LocationNode) WHERE f.type = 'Fortification' "
                              "RETURN f.id ORDER BY f.id LIMIT 1",
                        {"c": seat[0]})
            fort = frow[0] if frow else None
        if not fort:
            fort = _fort_around(conn, pid)
        if not fort:
            return None
        # roster of the player's hall (both housing shapes), sorted for
        # deterministic casting
        rows = _rows(conn,
                     "MATCH (f:LocationNode {id: $f})-[:CONTAINS]->"
                     "(b:LocationNode)<-[:LOCATED_IN]-(c:Character) "
                     "WHERE b.type = 'Structure' AND " + de.alive('c') +
                     " AND NOT 'Player' IN c.roles "
                     "RETURN c.id, c.name, c.roles", {"f": fort})
        rows += _rows(conn,
                      "MATCH (f:LocationNode {id: $f})<-[:LOCATED_IN]-"
                      "(c:Character) WHERE " + de.alive('c') +
                      " AND NOT 'Player' IN c.roles "
                      "RETURN c.id, c.name, c.roles", {"f": fort})
        seen, people = set(), []
        for cid, name, roles in sorted(rows):
            if cid in seen:
                continue
            seen.add(cid)
            people.append({"cid": cid, "name": name,
                           "key": role_key_of(roles or [])})
        if len(people) < 2:
            return None
        lead = next((p for p in people if p["key"] == "marshal"), None) \
            or next((p for p in people if p["key"] == "steward"), None) \
            or people[0]
        second = next((p for p in people
                       if p["cid"] != lead["cid"]
                       and p["key"] in ("household_knight", "guard",
                                        "guard_sergeant")), None) \
            or next((p for p in people if p["cid"] != lead["cid"]), None)
        if not second:
            return None
        return dr.create_willed_thread(conn, fort, tkey, lead, second,
                                       _dt.date.fromordinal(day_ord))
    except Exception as exc:
        print(f"[war] {tkey} skipped: {exc}")
        return None


def _player_side(conn, war):
    """(side, player_title_in_that_realm) or (None, None). The player being
    the belligerent RULER himself is not a summons — that war is his own
    (M9 territory)."""
    pid, tids = _player_and_titles(conn)
    if not pid or not tids:
        return None, None
    ctx = WarContext(conn, 0)
    for side, top, foe in (("attacker", war["attacker_title"], war["defender_title"]),
                           ("defender", war["defender_title"], war["attacker_title"])):
        members = set(ctx.members(top))
        if foe in members:
            members -= set(ctx.members(foe))
        mine = sorted(t for t in tids if t in members)
        if mine:
            if ctx.ruler_of(top) == pid:
                return None, None   # his own banner heads this war
            return side, mine[0]
    return None, None


def _send_summons(conn, war, day_ord, phase):
    """Mint the sealed instrument, once. phase='declare' serves the
    attacker's realm (the liege knows his own war); the defender's realm is
    served at delivery, when the realm legally knows."""
    if war.get("tier") != "A":
        return
    side, my_title = _player_side(conn, war)
    if not side:
        return
    if phase == "declare" and side != "attacker":
        return
    det = _det(war["detail"])
    if det.get("summons"):
        return
    raid = bool(det.get("raid"))
    if raid:
        # R1: a raid calls no vassal's banners - except the lord whose own
        # county is raided: his men ride against the raiders on HIS word.
        _pid_r, p_titles_r = _player_and_titles(conn)
        if side != "defender" or war.get("goal_title") not in (p_titles_r or ()):
            return
        my_title = war["goal_title"]
    # One OPEN muster owed at a time (2026-10-18). A count now has a duke AND
    # a king above him, each free to take the field, but the YOUR PART card
    # (summons_state) and player_answer hold one summons — a second open one
    # could not be answered, then was marked ignored. Once the first is
    # answered or its muster closed, a later war may call him again.
    if any(o["id"] != war["id"]
           and _summons_open(_det(o["detail"]).get("summons"), day_ord)
           for o in active_wars(conn)):
        return
    try:
        from db import post_engine as pe, war_deeds
        pid, _t = _player_and_titles(conn)
        ctx = WarContext(conn, day_ord)
        top = war["attacker_title"] if side == "attacker" \
            else war["defender_title"]
        sender = ctx.ruler_of(top)
        if not sender or not pid:
            return
        decl_did = (war_deeds.ensure_declaration(conn, war, ctx=ctx)
                    or war_deeds.deed_id_of(war["id"]))
        mdays = (RAID_MUSTER_DAYS_DEF if raid else _muster_days(conn, side, top))
        due = int(war["started_day"]) + mdays
        # Replay guard beyond the detail flag: an instrument for this war
        # may already exist from a crash window — REATTACH it to the war
        # rather than leaving the ledger blind to its own letter.
        existing = ""
        try:
            for l in pe.all_letters(conn):
                if l.get("war_ref") == war["id"] and \
                        l.get("instrument") == "summons":
                    existing = l.get("id", "")
                    if decl_did and decl_did not in (l.get("deed_ids") or []):
                        l["deed_ids"] = [decl_did]
                        pe.save_letter(conn, {**l, "id": existing})
                    break
        except Exception:
            pass

        # The OBLIGATION commits first, and unconditionally: the summons is a
        # ledger fact, not a letter. The physical instrument is best-effort
        # decoration — a fresh world without the post's lazy schema
        # (SLEEPS_AT et al.) must still owe its banners.
        det["summons"] = {"side": side, "title": my_title, "due": due,
                          "letter": existing}
        conn.execute("MATCH (w:WarNode {id: $id}) SET w.detail = $d",
                     {"id": war["id"], "d": json.dumps(det)})
        # No learn here: a summons SENT is not a summons READ (W5 audit; W7
        # carries the war's deed on the letter, learned on reading).
        if existing:
            return

        try:
            foe = _strip(det.get("def_name" if side == "attacker"
                                 else "atk_name", "the enemy"))
            # The sealed schedule is the clerk's narration; the liege's own
            # words are the model-written cover beneath it (instrument_cover).
            body = (f"A summons to muster: war is declared on {foe}, over "
                    f"{det.get('cb_name', 'a grievance')}. The lord's banners "
                    f"are owed at the muster. He is to answer by his own "
                    f"hand, or by his coin, before the host takes the field.")
            if raid:
                body = (f"A summons to muster: riders of {foe} are over the "
                        f"border and into the lord's lands. The liege rides to "
                        f"meet them, and the lord's men are owed at the muster "
                        f"within days, by his own hand or by his coin.")
            lid = pe.create_letter(conn, sender, pid, body, intent="summons",
                                   signed=True, origin="instrument")
            if lid:
                row = _one(conn, "MATCH (i:ItemNode {id: $id}) RETURN i.blob",
                           {"id": lid})
                blob = json.loads(row[0]) if row and row[0] else {}
                # instrument_id ties the letter to its pending answer
                # (diplomacy.SUMMONS_PREFIX), so the Letters window shows
                # the answers under it once the seal is broken.
                blob.update({"seal": "liege", "war_ref": war["id"],
                             "narration": True,
                             "instrument": "summons", "due_day": due,
                             "instrument_id": f"summons:{war['id']}",
                             "deed_ids": [decl_did] if decl_did else []})
                # BY HAND (2026-10-19): a summons is urgent. It is minted
                # QUEUED in the post nook of the LORD's seat (the herald's
                # ride is already inside the war's delivery delay), flagged
                # urgent so the courier walks it up to him instead of
                # dropping it on the desk. No seat nook: today's lane.
                seat_nook = None
                try:
                    seat = pe.place_of_char(conn, pid)
                    seat_nook = pe.post_nook(conn, seat) if seat else None
                    if seat_nook:
                        blob.update({"urgent": True, "from_place": seat,
                                     "to_place": seat})
                except Exception as exc:
                    print(f"[war] summons seat nook skipped: {exc}")
                    seat_nook = None
                conn.execute("MATCH (i:ItemNode {id: $id}) SET i.blob = $b",
                             {"id": lid, "b": json.dumps(blob)})
                if seat_nook:
                    pe._place_item(conn, lid, seat_nook)
                det["summons"]["letter"] = lid
                conn.execute("MATCH (w:WarNode {id: $id}) SET w.detail = $d",
                             {"id": war["id"], "d": json.dumps(det)})
                try:
                    from db import instrument_cover
                    instrument_cover.queue(
                        conn, lid, {"id": f"summons:{war['id']}",
                                    "kind": "muster_summons",
                                    "from_cid": sender, "to_cid": pid}, body)
                except Exception as exc:
                    print(f"[war] summons cover skipped: {exc}")
        except Exception as exc:
            print(f"[war] summons letter skipped (obligation stands): {exc}")
    except Exception as exc:
        print(f"[war] summons skipped: {exc}")


def _send_defender_notice(conn, war, day_ord):
    """OI-3033: urgent herald declaration letter at delivery when player holds defender_title."""
    det = _det(war["detail"])
    if war.get("tier") != "A" or _player_belligerent(conn, war) != "defender" or det.get("defender_notice"): return
    try:
        from db import dungeon as _dg_dn, instrument_cover, post_engine as pe, war_deeds
        pid, ctx = _player_and_titles(conn)[0], WarContext(conn, day_ord)
        sender = ctx.ruler_of(war["attacker_title"])
        if not pid or not sender or sender == pid: return
        decl_did, raid = war_deeds.ensure_declaration(conn, war, ctx=ctx) or war_deeds.deed_id_of(war["id"]), bool(det.get("raid"))
        mdays = RAID_MUSTER_DAYS_DEF if raid else _muster_days(conn, "defender", war["defender_title"])
        atk, dfd = _strip(det.get("atk_name", "the enemy")), _strip(det.get("def_name", "your lands"))
        body = (f"A herald reports that riders of {atk} have crossed into {_strip(det.get('goal_name', dfd))}. Your banners will muster within {mdays} days." if raid else
                f"A herald of {atk} has delivered a declaration of war upon {dfd}, over {det.get('cb_name', 'a grievance')}. Your banners will muster within {mdays} days.")
        det["defender_notice"] = {"day": int(day_ord), "letter": ""}
        conn.execute("MATCH (w:WarNode {id: $id}) SET w.detail = $d", {"id": war["id"], "d": json.dumps(det)})
        lid = next((l.get("id", "") for l in pe.all_letters(conn) if l.get("recipient_cid") == pid and (l.get("war_ref") == war["id"] or (decl_did and decl_did in (l.get("deed_ids") or [])))), "") or pe.create_letter(conn, sender, pid, body, intent="news", signed=True, origin="instrument")
        if lid:
            row = _one(conn, "MATCH (i:ItemNode {id: $id}) RETURN i.blob", {"id": lid})
            blob, captive = (json.loads(row[0]) if row and row[0] else {}), bool(_dg_dn.edge_of(conn, pid))
            blob.update({"body": body, "seal": "herald", "war_ref": war["id"], "narration": True, "instrument": "war_declaration", "urgent": True, "deed_ids": [decl_did] if decl_did else []})
            seat = None if captive else pe.place_of_char(conn, pid)
            nook = pe.post_nook(conn, seat) if seat else None
            if nook: blob.update({"from_place": seat, "to_place": seat})
            conn.execute("MATCH (i:ItemNode {id: $id}) SET i.blob = $b", {"id": lid, "b": json.dumps(blob)})
            if captive: pe._give_to_player(conn, pe.load_letter(conn, lid), pid, state="delivered_hand")
            elif nook and blob.get("state") in ("", "queued", "delivered_room"): pe._place_item(conn, lid, nook)
            elif not nook and blob.get("state") in ("", "queued", "delivered_room"): pe._give_to_player(conn, pe.load_letter(conn, lid), pid, state="delivered_hand")
            det["defender_notice"]["letter"] = lid
            conn.execute("MATCH (w:WarNode {id: $id}) SET w.detail = $d", {"id": war["id"], "d": json.dumps(det)})
            instrument_cover.queue(conn, lid, {"id": f"wdecl:{war['id']}", "kind": "war_declaration", "from_cid": sender, "to_cid": pid}, body)
        _journal(conn, pid, body, f"def_notice_{war['id']}")
    except Exception as exc: print(f"[war] defender notice skipped: {exc}")

KINGS_PEACE_COOLDOWN, KINGS_PEACE_TRUCE_DAYS = 30, 1095

def _common_liege_title(ctx, liege_cid, atk_t, dfd_t):
    def _anc(t):
        out, cur = [], ctx._liege.get(t)
        while cur and cur not in out and len(out) < 6: out.append(cur); cur = ctx._liege.get(cur)
        return out
    return next((t for t in _anc(atk_t) if t in set(_anc(dfd_t)) and ctx.ruler_of(t) == liege_cid), "")

def kings_peace_why(conn, liege_cid, war_id, day_ord):
    war = next((w for w in active_wars(conn) if w["id"] == war_id and w.get("status") in ("herald", "raging")), None)
    if not war: return False, "no such war still stands"
    if not _det(war["detail"]).get("private") or war.get("cb") == "cb_independence": return False, "only a private quarrel between your vassals answers to the King's Peace"
    ctx = WarContext(conn, int(day_ord))
    if not _common_liege_title(ctx, liege_cid, war["attacker_title"], war["defender_title"]): return False, "you are not the common liege of both houses"
    atk_cid = ctx.ruler_of(war["attacker_title"])
    if not atk_cid or atk_cid == liege_cid: return False, "there is no vassal aggressor to command"
    if int(((_PASS_STATE.get("state") or _load_state(conn)).get("kings_peace_cd") or {}).get(war_id) or 0) > int(day_ord): return False, "you have already commanded the King's Peace this month"
    return True, ""

def _apply_kings_peace(conn, war, liege_cid, choice, day_ord):
    ctx, atk_t, dfd_t = WarContext(conn, int(day_ord)), war["attacker_title"], war["defender_title"]
    atk_cid, dfd_cid = ctx.ruler_of(atk_t), ctx.ruler_of(dfd_t)
    if choice == "obey":
        _make_peace(conn, war, "white", int(day_ord), [], terms=[])
        conn.execute("MATCH (a:TitleNode {id: $a})-[tr:TRUCE_WITH]->(b:TitleNode {id: $b}) WHERE tr.war_id = $w AND tr.until_day < $u SET tr.until_day = $u", {"a": atk_t, "b": dfd_t, "w": war["id"], "u": int(day_ord) + KINGS_PEACE_TRUCE_DAYS})
        _bump_opinion(conn, atk_cid, liege_cid, -10); _bump_opinion(conn, dfd_cid, liege_cid, +15)
    else:
        _bump_opinion(conn, liege_cid, atk_cid, -25)
        if liege_cid and atk_t and not _one(conn, "MATCH (c:Character {id: $c})-[cl:CLAIM_ON]->(t:TitleNode {id: $t}) WHERE cl.kind = 'fabricated' AND (cl.expires_day = 0 OR cl.expires_day >= $d) RETURN cl.since_day", {"c": liege_cid, "t": atk_t, "d": int(day_ord)}):
            conn.execute("MATCH (c:Character {id: $c}), (t:TitleNode {id: $t}) CREATE (c)-[:CLAIM_ON {kind: 'fabricated', since_day: $d, expires_day: $e}]->(t)", {"c": liege_cid, "t": atk_t, "d": int(day_ord), "e": int(day_ord) + 365})
        own_st = _PASS_STATE.get("state") is None; st = _load_state(conn) if own_st else _PASS_STATE["state"]
        st.setdefault("kings_peace_defied", {})[atk_t] = int(day_ord) + 365
        if own_st: _save_state(conn, st)

def _kp_narrate(conn, inst):
    from db import diplomacy as dp
    p, pid = inst.get("payload") or {}, dp.player_id(conn)
    a, b, out = dp.label_of(conn, pid, inst["from_cid"]), dp.label_of(conn, pid, inst["to_cid"]), p.get("outcome")
    txt = (f"{a} has laid down arms in obedience to the King's Peace." if out == "obey" else f"{a} has defied the King's Peace; the private war goes on." if out == "defy" else f"The private war was already over before the order reached {a}.") if inst.get("kind") == "kings_peace_reply" else f"{a} commands {b} to lay down arms and keep the King's Peace at once."
    return txt + (f" {str(p.get('cover') or '').strip()}" if str(p.get("cover") or "").strip() else "")

def _kp_arrive(conn, inst, day):
    p = inst.get("payload") or {}
    war = next((w for w in active_wars(conn) if w["id"] == p.get("war_id") and w["status"] in ("herald", "raging")), None)
    if p.get("ask"):
        if not war: inst["state"] = "void"
        return []
    _rep = lambda o: [] if inst.get("in_person") else [{"spawn": {"kind": "kings_peace_reply", "from_cid": inst["to_cid"], "to_cid": inst["from_cid"], "from_title": inst.get("to_title", ""), "to_title": inst.get("from_title", ""), "payload": {"war_id": p.get("war_id"), "outcome": o, "cover": ""}, "reply_of": inst["id"]}}]
    if not war: inst["state"], p["outcome"] = "void", "void"; return _rep("void")
    ctx, atk_cid, liege_cid = WarContext(conn, int(day)), inst["to_cid"], inst["from_cid"]
    vals, ratio = _vals_of(conn, ctx, atk_cid), ctx.strength(p.get("liege_title") or "") / max(1, ctx.strength(war["attacker_title"]))
    obey_p = max(0.05, min(0.95, 0.50 + ctx.opinion(atk_cid, liege_cid) / 200.0 + ctx.fear(atk_cid, liege_cid) / 150.0 + (vals.get("honour", 0) - vals.get("boldness", 0)) / 300.0 + min(0.25, max(-0.20, (ratio - 1.5) * 0.10))))
    choice = "obey" if h01(f"kings_peace|{war['id']}|{day}") < obey_p else "defy"
    _apply_kings_peace(conn, war, liege_cid, choice, int(day)); p["outcome"] = choice
    if inst.get("in_person"): inst["state"] = "answered"
    return _rep(choice)

def _kp_on_answer(conn, inst, choice, day):
    p = inst.get("payload") or {}
    war = next((w for w in active_wars(conn) if w["id"] == p.get("war_id") and w["status"] in ("herald", "raging")), None)
    if not war: return [{"line": "The war is already over."}]
    _apply_kings_peace(conn, war, inst["from_cid"], choice, int(day)); p["outcome"] = choice
    return [{"line": "You lay down your arms and keep the King's Peace." if choice == "obey" else "You defy the command; your liege will remember it."}]

def register_kings_peace():
    from db import diplomacy as dp
    dp.register_kind("kings_peace", arrive=_kp_arrive, answers=lambda i: [{"id": "obey", "label": "Obey the King's Peace"}, {"id": "defy", "label": "Defy the order"}] if (i.get("payload") or {}).get("ask") else [], on_answer=_kp_on_answer, narrate=_kp_narrate)
    dp.register_kind("kings_peace_reply", narrate=_kp_narrate)

def demand_kings_peace(conn, liege_cid, war_id, via, day_ord, *, note=""):
    register_kings_peace()
    ok, why = kings_peace_why(conn, liege_cid, war_id, day_ord)
    if not ok: return {"ok": False, "reason": why, "lines": []}
    from db import diplomacy as dp
    war, ctx = next(w for w in active_wars(conn) if w["id"] == war_id), WarContext(conn, int(day_ord))
    atk_t, dfd_t = war["attacker_title"], war["defender_title"]
    common_t, atk_cid = _common_liege_title(ctx, liege_cid, atk_t, dfd_t), ctx.ruler_of(atk_t)
    own_st = _PASS_STATE.get("state") is None; st = _load_state(conn) if own_st else _PASS_STATE["state"]
    st.setdefault("kings_peace_cd", {})[war_id] = int(day_ord) + KINGS_PEACE_COOLDOWN
    if own_st: _save_state(conn, st)
    sent = dp.send(conn, "kings_peace", liege_cid, atk_cid, {"war_id": war_id, "liege_title": common_t, "atk_title": atk_t, "def_title": dfd_t, "ask": bool(atk_cid == dp.player_id(conn)), "note": str(note or "")[:240], "cover": ""}, int(day_ord), from_title=common_t, to_title=atk_t, immediate=(via == "present"))
    dp.after_commit(conn, sent["letters"])
    out = (dp.load_state(conn)["instruments"].get(sent["id"], {}).get("payload") or {}).get("outcome") or "sent"
    return {"ok": True, "inst_id": sent["id"], "arrive_day": int(sent["arrive_day"]), "outcome": out, "lines": [f"Your command of the King's Peace has been {'delivered' if via == 'present' else 'dispatched'}."]}


def _summons_open(s, today):
    """A summons still waiting on the player: unanswered, muster not closed."""
    return bool(s) and not s.get("answer") and int(s.get("due") or 0) >= today


def summons_state(conn, known_only=False):
    """The YOUR PART card: the live unanswered (or answered) summons.
    known_only=True (the lord-facing readers) returns None while the
    summons' letter has not reached his hand: he cannot know a paper that
    still lies queued at a nook or sealed on his desk. player_answer and the
    span engine read the ledger fact (the default)."""
    row = _one(conn, "MATCH (g:GameState) RETURN g.current_date")
    today = row[0].toordinal() if row and row[0] else 0
    held = [(w, _det(w["detail"])) for w in active_wars(conn)]
    held = [(w, det) for w, det in held if det.get("summons")]
    # A count's duke and king may each have called him (one OPEN summons at
    # a time, _send_summons): the open one is the card, else the first.
    held.sort(key=lambda wd: not _summons_open(wd[1]["summons"], today))
    for w, det in held[:1]:
        s = det["summons"]
        # Who calls the banners: a count's summons may come from his duke or
        # from the king above him, so the inbox names the sender.
        top = w["attacker_title"] if s.get("side") == "attacker" \
            else w["defender_title"]
        hr = _one(conn, "MATCH (h:Character)-[:HOLDS_TITLE]->(t:TitleNode {id: $t}) "
                        "RETURN h.id, h.name, t.name ORDER BY h.id LIMIT 1", {"t": top})
        if known_only:
            from db import diplomacy
            if not diplomacy.letter_known(conn, s.get("letter") or ""):
                return None
        return {"war_id": w["id"], "due_day": int(s.get("due") or 0),
                "letter": s.get("letter") or "",
                "letter_id": s.get("letter") or "",
                "from_cid": (hr[0] or "") if hr else "",
                "from_name": (hr[1] or "") if hr else "",
                "from_title_name": (hr[2] or "") if hr else "",
                "from_title_id": top or "",
                "days_left": max(0, int(s.get("due") or 0) - today),
                "answer": s.get("answer") or "",
                "atk_name": det.get("atk_name", ""),
                "def_name": det.get("def_name", ""),
                "side": s.get("side", "")}
    return None


def player_answer(conn, action, note="", reply_letter_id=""):
    """The player's answer to the live summons — letter-form replies and
    spoken verbs both land here."""
    if action not in ANSWER_KINDS:
        return {"ok": False, "reason": "no such answer"}
    s = summons_state(conn)
    if not s:
        return {"ok": False, "reason": "no summons stands against you"}
    if s["answer"]:
        return {"ok": False, "reason": "you have already answered"}
    row = _one(conn, "MATCH (g:GameState) RETURN g.current_date")
    today = row[0].toordinal() if row and row[0] else 0
    if today > s["due_day"]:
        return {"ok": False, "reason": "the muster has closed"}

    wrow = _one(conn, "MATCH (w:WarNode {id: $id}) RETURN w.detail, "
                      "w.attacker_title, w.defender_title",
                {"id": s["war_id"]})
    det = _det(wrow[0])
    summ = det.get("summons") or {}
    my_title = summ.get("title")
    top = wrow[1] if s["side"] == "attacker" else wrow[2]
    pid, _t = _player_and_titles(conn)
    ctx = WarContext(conn, today)
    liege = ctx.ruler_of(top)
    lines = []

    if action == "beg_off":
        strength = ctx._title.get(my_title, ("", 0, 0, "", ""))[2]
        banners = int(strength * COMMIT_FULL)
        scutage = int(math.ceil(banners / 100.0 * WAR_CHEST_UPKEEP
                                * WAR_CHEST_DAYS * SCUTAGE_MULT)) or 1
        grow = _one(conn, "MATCH (t:TitleNode {id: $t}) "
                          "RETURN coalesce(t.gold, 0)", {"t": my_title})
        have = int(grow[0]) if grow else 0
        if have < scutage:
            return {"ok": False,
                    "reason": f"your county cannot raise the scutage "
                              f"({scutage} gold)"}
        purse.transfer(conn, (purse.TITLE, my_title), (purse.TITLE, top),
                       scutage, why="scutage")
        lines.append(f"The scutage is paid — {scutage} gold, and your men "
                     f"stay at their ploughs.")
    elif action == "refuse":
        _bump_opinion(conn, liege, pid, REFUSE_OPINION)
        lines.append("You refuse the call. Your liege will remember it.")
    else:
        lines.append("Your banners will answer the call."
                     if action == "answer_call"
                     else "Your banners will march; you stay to hold "
                          "your own hall.")
        # The hall makes ready: whetstones, the count, the muster, the gate.
        _will_war_thread(conn, "muster_thread", today)

    summ["answer"] = action
    summ["answer_day"] = today
    clean_note = " ".join(str(note or "").split())[:240]
    if clean_note:
        summ["answer_note"] = clean_note
    if reply_letter_id:
        summ["reply_letter_id"] = str(reply_letter_id)
    det["summons"] = summ
    conn.execute("MATCH (w:WarNode {id: $id}) SET w.detail = $d",
                 {"id": s["war_id"], "d": json.dumps(det)})
    _journal(conn, pid, lines[0], f"summons_{s['war_id']}_{action}")
    try:
        from db import diplomacy
        diplomacy.mark_letter_read(conn, s.get("letter") or summ.get("letter") or "")
    except Exception as exc:
        print(f"[war] summons letter read-mark skipped: {exc}")
    return {"ok": True, "lines": lines, "answer": action,
            "reply_letter_id": str(reply_letter_id or "")}


# ---------------------------------------------------------------------------
# M9: crowns & chains — the player's own statecraft. Declarations run the
# SAME machinery and gates as the weekly evaluators; suing for peace asks
# a keyed ear; the prisoner loop moves real gold and real residency.
# ---------------------------------------------------------------------------

def _player_war_title(conn):
    """(pid, title, kind): the title the player's wars are made in.
    kind 'top' — he RULES his own realm top; any lawful war is his to make.
    kind 'vassal' — he is sworn (military options, 2026-10): his wars are
    PRIVATE — against a fellow direct vassal of his liege, or against the
    liege himself for independence — never across the realm's border, which
    stays the liege's war to make. (pid, None, None) when he holds nothing."""
    pid, tids = _player_and_titles(conn)
    if not pid or not tids:
        return pid, None, None
    ctx = WarContext(conn, 0)
    tids = sorted(tids, key=lambda t: (
        -de.TIER_ORDER.get(ctx._title.get(t, ("",))[0], 0), t))
    top = tids[0]
    return pid, top, ("top" if ctx.realm_top(top) == top else "vassal")


def _player_top(conn):
    """(pid, top_title) when the player RULES his own realm top — a count
    sworn to a liege gets (pid, None). Kept for the callers that mean the
    REALM (prisoners, the crown's third); war-making reads
    _player_war_title, which knows a vassal's private wars."""
    pid, top, kind = _player_war_title(conn)
    return pid, (top if kind == "top" else None)


# The marshal's counsel bands: (floor ratio, the band's representative ratio).
# counsel_for reads the floors, perceived_ratio hands a KNOWN realm's band
# representative back instead of the float - one table, so the two stay in
# step (each representative lies INSIDE its band: counsel_for(rep) is the
# band it stands for).
COUNSEL_BANDS = (
    (2.0, 2.0),                    # favoured: two spears to their one
    (1.2, 1.35),                   # favoured: the marshal likes the count
    (COUNSEL_EVEN_RATIO, 1.0),     # an even match
    (0.5, 0.65),                   # likely to lose
    (0.0, 0.35),                   # cut to pieces
)


def counsel_band_ratio(ratio):
    """The representative ratio of the counsel band `ratio` falls in."""
    r = float(ratio)
    for floor, rep in COUNSEL_BANDS:
        if r >= floor:
            return rep
    return COUNSEL_BANDS[-1][1]


def _player_war_top(conn, ctx):
    """(pid, the player's war title) read through `ctx` and remembered on it
    (the same pick as _player_war_title, without a second WarContext)."""
    hit = getattr(ctx, "_player_war", None)
    if hit is None:
        pid, tids = _player_and_titles(conn)
        top = None
        if pid and tids:
            top = sorted(tids, key=lambda t: (
                -de.TIER_ORDER.get(ctx._title.get(t, ("",))[0], 0), t))[0]
        hit = ctx._player_war = (pid, top)
    return hit


def perceived_ratio(conn, viewer_top, def_top, ctx=None):
    """Our banners against theirs as the marshal counts them.

    For the AI (every viewer_top that is not the player's war title) this is
    the TRUE ratio, unchanged. For the PLAYER'S war title it reads the
    knowledge tier of the realm he is sizing up (realm_knowledge, Argon F2):
      UNKNOWN - None: "we cannot count banners we have never seen";
      KNOWN   - the representative of the counsel band the true ratio falls
                in (COUNSEL_BANDS), never the float;
      REAL    - the live ratio for his own titles, vassals and liege, else
                the dated report's (our live count over its snapshot).
    Every caller must treat None as "the marshal cannot count them"."""
    if ctx is None:
        row = _one(conn, "MATCH (g:GameState) RETURN g.current_date")
        ctx = WarContext(conn, row[0].toordinal() if row and row[0] else 0)
    exc_a = def_top if def_top in ctx.members(viewer_top) else None
    exc_d = viewer_top if viewer_top in ctx.members(def_top) else None
    true_ratio = ctx.strength(viewer_top, exclude=exc_a) / max(1, ctx.strength(def_top, exclude=exc_d))
    pid, ptop = _player_war_top(conn, ctx)
    if not pid or not ptop or viewer_top != ptop:
        return true_ratio
    sv = getattr(ctx, "_rk_survey", None)
    if sv is None:
        from db import realm_knowledge
        sv = ctx._rk_survey = realm_knowledge.survey(conn, pid, ctx.day_ord or None)
    src = sv.ratio_source(def_top)
    if src == "live":
        return true_ratio
    if src == "report":
        fig = (sv.report(def_top) or {}).get("figures") or {}
        # "rmil" is the whole realm's banners (what ctx.strength(def_top)
        # counts); "mil" is the one title's own - the only figure an older
        # two-figure report holds.
        seen_mil = fig.get("rmil") if fig.get("rmil") is not None else fig.get("mil")
        if seen_mil is not None:
            return ctx.strength(viewer_top, exclude=exc_a) / max(1, int(seen_mil))
        if fig.get("ratio") is not None:
            return float(fig["ratio"])
        return counsel_band_ratio(true_ratio)
    if src == "band":
        return counsel_band_ratio(true_ratio)
    return None


def perceived_side_ratio(conn, war, side, ctx=None):
    """`perceived_ratio` for a war card: our SIDE's banners (leader and
    allies) against theirs (Realm Statecraft 3.2, Argon F8). With no ally on
    either side this is exactly perceived_ratio(leader, leader). With allies
    the true sums are fogged by the same knowledge law (Argon F2/F1) applied
    to the FOE LEADER's realm - the lord who fights as an ally is not the
    viewer_top perceived_ratio fogs, so it would otherwise hand him the true
    float: live -> the sums; a dated report -> our sum over its figure; a band
    -> the counsel band of the true ratio; unseen -> None."""
    foe = "defender" if side == "attacker" else "attacker"
    mine, theirs = side_tops(war, side), side_tops(war, foe)
    if len(mine) == 1 and len(theirs) == 1:
        return perceived_ratio(conn, mine[0], theirs[0], ctx)
    if ctx is None:
        row = _one(conn, "MATCH (g:GameState) RETURN g.current_date")
        ctx = WarContext(conn, row[0].toordinal() if row and row[0] else 0)
    ours = sum(ctx.strength(t) for t in mine)
    true_ratio = ours / max(1, sum(ctx.strength(t) for t in theirs))
    pid, ptop = _player_war_top(conn, ctx)
    if not pid or not ptop or ptop not in mine:
        return true_ratio
    sv = getattr(ctx, "_rk_survey", None)
    if sv is None:
        from db import realm_knowledge
        sv = ctx._rk_survey = realm_knowledge.survey(conn, pid, ctx.day_ord or None)
    src = sv.ratio_source(theirs[0])
    if src == "live":
        return true_ratio
    if src == "report":
        fig = (sv.report(theirs[0]) or {}).get("figures") or {}
        seen_mil = fig.get("rmil") if fig.get("rmil") is not None else fig.get("mil")
        if seen_mil is not None:
            return ours / max(1, int(seen_mil))
        if fig.get("ratio") is not None:
            return float(fig["ratio"])
        return counsel_band_ratio(true_ratio)
    if src == "band":
        return counsel_band_ratio(true_ratio)
    return None


def counsel_for(ratio):
    """(risk, sentence) for a perceived ratio; None = unseen realm."""
    if ratio is None:
        return "unknown", "The marshal cannot count banners he has never seen."
    if ratio >= COUNSEL_BANDS[0][0]:
        return "favoured", "We would go two spears to their one."
    if ratio >= COUNSEL_BANDS[1][0]:
        return "favoured", "The marshal likes our count of banners."
    if ratio >= COUNSEL_BANDS[2][0]:
        return "even", "An even match; the dice would earn their keep."
    if ratio >= COUNSEL_BANDS[3][0]:
        return "likely_loss", "The marshal's count says we are likely to lose."
    return "ruinous", "The marshal says we would be cut to pieces."


def lawful_causes(conn):
    """The council's list: every cause of war the ledger would honor from
    the player's hand TODAY — the same validity, truce, busy, chest and
    strength gates the weekly evaluators face. Sentences, no numbers."""
    row = _one(conn, "MATCH (g:GameState) RETURN g.current_date")
    today = row[0].toordinal() if row and row[0] else 0
    pid, top, kind = _player_war_title(conn)
    if not top:
        return {"eligible": False, "causes": [],
                "line": "You hold no banner to raise."}
    private = kind == "vassal"
    wars = active_wars(conn)
    busy = _tops_at_war(wars)
    ctx = WarContext(conn, today)
    if top in busy:
        return {"eligible": False, "causes": [],
                "line": "Your banner is already in the field."}
    liege_sf_only = False
    if ctx.realm_top(top) in busy:
        s = summons_state(conn, known_only=True)
        if (private and not (s and s.get("answer") in ("answer_call", "send_banners"))
                and _vulnerable_for_second_front(conn, ctx.realm_top(top), wars=wars)):
            liege_sf_only = True
        else:
            if s and not s.get("answer"):
                line = "Your liege is at war and has called your banners — answer the summons first."
            elif s and s.get("answer") in ("answer_call", "send_banners"):
                line = "Your banners are already committed to your liege's war."
            else:
                line = "Your liege's realm is at war; no private war may be raised until peace returns."
            return {"eligible": False, "causes": [], "line": line}
    strength_a = ctx.strength(top)
    if strength_a <= 0:
        return {"eligible": False, "causes": [],
                "line": "A realm with no men raises no banners."}
    chest_need = int(strength_a * HOST_COMMIT_FRAC / 100.0
                     * WAR_CHEST_UPKEEP * WAR_CHEST_DAYS) + 1
    if ctx.gold(top) < chest_need:
        return {"eligible": False, "causes": [],
                "line": "The chest cannot feed a host through a season — "
                        "no clerk will seal a war it cannot pay for."}
    causes = []
    liege = ctx._liege.get(top) if private else None
    if liege_sf_only:
        candidates = [liege] if liege else []
    elif private:
        # A sworn lord's wars are PRIVATE: his fellow direct vassals of the
        # same liege (the liege sits it out), and the liege himself — for
        # independence only. The realm's outer border is never his to cross.
        candidates = sorted(t for t, l in ctx._liege.items()
                            if l == liege and t != top
                            and not ctx.is_demesne(t))
        if liege:
            candidates.append(liege)
    else:
        candidates = _evaluators(conn)
    defied_map = (_load_state(conn).get("kings_peace_defied") or {})
    defiant = {t for t, until in defied_map.items()
               if int(until or 0) >= today and t != top and t in ctx.members(top)
               and not ctx.is_demesne(t) and ctx.ruler_of(t) != pid}
    for dt in sorted(defiant):
        if not liege_sf_only and dt not in candidates:
            candidates.append(dt)
    peace_faith = _religion_facts(conn, today).get("peace_faith") or ""
    fa = ctx.faith_of(top) or _char_faith(conn, pid)
    peace_blocked = False
    for def_top in candidates:
        if def_top == top or def_top.startswith("probe_"):
            continue
        is_defiant = def_top in defiant
        fb = ctx.faith_of(def_top) or _char_faith(conn, ctx.ruler_of(def_top))
        if peace_faith and fa and fa == fb and fa == peace_faith:
            peace_blocked = True
            continue
        sf_only = False
        if (not is_defiant and def_top in busy) or ctx.realm_top(def_top) in busy:
            if not _can_second_front(conn, ctx, def_top, busy, wars): continue
            sf_only = True
        if not private and not is_defiant and ctx.realm_top(top) == ctx.realm_top(def_top):
            continue   # no civil wars for a realm top (v1), save a defied King's Peace
        if ctx.truce_between(top, def_top):
            continue
        if ctx.strength(def_top) <= 0:
            continue
        # Honest counsel: a weaker target is LISTED with the risk said
        # aloud, never silently hidden (the AI evaluator keeps its floor).
        ratio = perceived_ratio(conn, top, def_top, ctx)
        # Non-raid causes (claims, de jure, holy, excommunicated, succession,
        # demand fealty) stand beside cb_border_raid — a raid must never shadow them.
        if is_defiant:
            order = ["cb_claim"]
        else:
            order = [c for c in war_catalog.all_ids() if c != "cb_demand_fealty"]
            if not private:
                order.append("cb_demand_fealty")
        for cb_id in order:
            if sf_only and cb_id not in _SECOND_FRONT_CBS:
                continue
            if private and not is_defiant and ((def_top == liege) != (cb_id == "cb_independence")):
                continue   # against the liege: independence only; else never
            cb = war_catalog.get(cb_id)
            openings = cb["valid"](conn, ctx, top, def_top)
            if not openings:
                continue
            risk, counsel = counsel_for(ratio)
            causes.append({
                "cb": cb_id,
                "def_top": def_top,
                "private": bool(private or is_defiant),
                "line": f"{cb['name'].capitalize()}, against "
                        f"{ctx.title_name(def_top)}.",
                "counsel": counsel,
                "risk": risk,
            })
    if not causes and peace_blocked:
        return {"eligible": False, "causes": [], "peace_of_god": True, "line": "The Peace of God stills swords between realms of the same faith."}
    out_lc = {"eligible": True, "causes": causes, "line": ("The clerks find no lawful cause this season." if not causes else "The council has causes enough, if you want them.")}
    if peace_blocked: out_lc["peace_of_god"] = True
    return out_lc


def player_declare(conn, cb_id, def_top, terms=None):
    """The player's own declaration — through _declare_war itself, after
    re-proving every gate lawful_causes showed him (the panel may be
    stale). His own top empties its fields at the muster like any other
    (a sworn lord's PRIVATE war musters at the ordinary share). `terms`
    (military options) are the demands his sealed letter states; with them
    the declaration is an ULTIMATUM the other court may yield to at
    delivery (_instrument_effect) instead of fighting."""
    row = _one(conn, "MATCH (g:GameState) RETURN g.current_date")
    today = row[0].toordinal() if row and row[0] else 0
    pid, top, kind = _player_war_title(conn)
    if not top:
        return {"ok": False, "reason": "you hold no banner to raise"}
    lc = lawful_causes(conn)
    cause = next((c for c in lc.get("causes") or []
                  if c["cb"] == cb_id and c["def_top"] == def_top), None)
    if not lc.get("eligible") or not cause:
        if lc.get("peace_of_god"):
            ctx_p, pf = WarContext(conn, today), _religion_facts(conn, today).get("peace_faith") or ""
            if pf and (ctx_p.faith_of(top) or _char_faith(conn, pid)) == (ctx_p.faith_of(def_top) or _char_faith(conn, ctx_p.ruler_of(def_top))) == pf:
                return {"ok": False, "reason": "the Peace of God stills swords between realms of the same faith"}
        return {"ok": False, "reason": "no such lawful cause stands today"}
    ctx = WarContext(conn, today)
    cb = war_catalog.get(cb_id)
    openings = cb["valid"](conn, ctx, top, def_top)
    if not openings:
        return {"ok": False, "reason": "the cause has gone stale"}
    opening = ({"goal_title": def_top, "claimant_cid": pid}
               if cb_id == "cb_claim" and def_top in ctx.members(top)
               and any(cl == pid and t == def_top and k in war_catalog.CLAIM_KINDS and (not exp or exp >= today)
                       for cl, t, k, exp in ctx.claims())
               else openings[0])
    wid = _declare_war(conn, ctx, cb_id, top, def_top, opening,
                       today, [], private=bool(cause.get("private")), terms=terms,
                       raid=war_catalog.is_raid(cb_id))
    if kind == "vassal" and def_top not in ctx.members(top):
        # Brawling vassals: his liege takes a dim view of a private war.
        _bump_opinion(conn, ctx.ruler_of(ctx._liege.get(top)), pid, -10)
    det = _det(_one(conn, "MATCH (w:WarNode {id: $id}) RETURN w.detail",
                    {"id": wid})[0])
    _journal(conn, pid,
             f"Your herald rides with the declaration: war upon "
             f"{_strip(det.get('def_name', 'the enemy'))}, over "
             f"{det.get('cb_name', 'a grievance')}. It is law when the "
             f"letter lands.",
             f"declare_{wid}")
    return {"ok": True, "war_id": wid,
            "lines": ["The seal goes into the wax, and a rider goes into "
                      "the dark. It is done — or will be, when the letter "
                      "lands."]}


def player_war_side(conn, war, det=None):
    """Side the player fights on in `war` ('attacker', 'defender', or None):
    checks summons.side first, else matches ALL of the player's held titles
    against attacker_title, defender_title, and ally lists."""
    if not war:
        return None
    d = det if isinstance(det, dict) else _det(war.get("detail"))
    s_side = (d.get("summons") or {}).get("side")
    if s_side in ("attacker", "defender"):
        return s_side
    if conn is None:
        return None
    _pid, tids = _player_and_titles(conn)
    if not tids:
        return None
    tset = set(tids)
    if war.get("attacker_title") in tset:
        return "attacker"
    if war.get("defender_title") in tset:
        return "defender"
    al = d.get("allies") if isinstance(d.get("allies"), dict) else {}
    if tset & (set(al.get("attacker") or ()) | set(d.get("atk_allies") or ())):
        return "attacker"
    if tset & (set(al.get("defender") or ()) | set(d.get("def_allies") or ())):
        return "defender"
    return None


def _player_belligerent(conn, war):
    """The side the player RULES in this war, or None — suing for peace is
    the ruler's act, never a vassal's (a sworn lord rules his own PRIVATE
    war, so his title counts there too). Checks ALL held titles so inheriting
    a higher rank mid-war never strips control of an active lower-tier war."""
    _pid, tids = _player_and_titles(conn)
    if not tids:
        return None
    tset = set(tids)
    if war["attacker_title"] in tset:
        return "attacker"
    if war["defender_title"] in tset:
        return "defender"
    return None


def _player_ally_side(conn, war):
    """The side the player fights on as an ALLY (any of his held titles is in
    the war's detail.allies), or None. Realm Statecraft 3.2, Argon F8: this is
    deliberately NOT `_player_belligerent` - orders, terms and suing for peace
    stay the leader's, and a war joined as an ally is never promoted to Tier
    A (the ledger never learns where the player stands)."""
    _pid, tids = _player_and_titles(conn)
    if not tids:
        return None
    tset = set(tids)
    for side in ("attacker", "defender"):
        if tset & set(war_allies(war, side)):
            return side
    return None


def player_role(conn, war):
    """(side, role): role 'leader' (he rules a belligerent title), 'ally'
    (he stands under a call), or (None, None)."""
    side = _player_belligerent(conn, war)
    if side:
        return side, "leader"
    side = _player_ally_side(conn, war)
    if side:
        return side, "ally"
    return None, None


def sue_for_peace(conn, war_id):
    """Send the other crown an offer of a WHITE PEACE (priced peace: every
    diplomatic act rides the courier). The answer arrives with the herald's
    return; whether they hear it is decided on the ARRIVAL day by
    peace_terms.acceptance. Cooldown unchanged."""
    row = _one(conn, "MATCH (g:GameState) RETURN g.current_date")
    today = row[0].toordinal() if row and row[0] else 0
    war = next((w for w in active_wars(conn) if w["id"] == war_id), None)
    if not war or war["status"] != "raging":
        return {"ok": False, "reason": "no such war still rages"}
    side = _player_belligerent(conn, war)
    if not side:
        return {"ok": False, "reason": "this war is not yours to end"}
    det = _det(war["detail"])
    from db import diplomacy as _dp, peace_terms
    pid = _dp.player_id(conn)
    if peace_terms._riding_offer(conn, pid, war_id):
        return {"ok": False, "reason": "your last offer is still on the road"}
    if today - int(det.get("sue_day") or -999) < SUE_COOLDOWN_DAYS:
        return {"ok": False,
                "reason": "their ear is still cold from the last asking"}
    r = peace_terms.send_offer(conn, war, side, "white", [], today)
    if not r.get("ok"):
        return r
    det["sue_day"] = today
    conn.execute("MATCH (w:WarNode {id: $id}) SET w.detail = $d",
                 {"id": war_id, "d": json.dumps(det)})
    n = int(r["arrive_day"]) - today
    return {"ok": True, "sent": True, "arrive_day": int(r["arrive_day"]),
            "lines": [f"Your herald rides with the offer of a white peace; "
                      f"he should reach them in {n} day{'s' if n != 1 else ''}."]}


def offer_capitulation(conn, war_id):
    """Give them what they came for - by courier, like every act of
    diplomacy. The enemy always accepts it on arrival."""
    war = next((w for w in active_wars(conn) if w["id"] == war_id), None)
    if not war or war["status"] != "raging":
        return {"ok": False, "reason": "no such war still rages"}
    side = _player_belligerent(conn, war)
    if not side:
        return {"ok": False, "reason": "this war is not yours to end"}
    row = _one(conn, "MATCH (g:GameState) RETURN g.current_date")
    today = row[0].toordinal() if row and row[0] else 0
    outcome = "defender" if side == "attacker" else "attacker"
    from db import peace_terms
    r = peace_terms.send_offer(conn, war, side, outcome, [], today,
                               capitulate=True)
    if not r.get("ok"):
        return r
    n = int(r["arrive_day"]) - today
    return {"ok": True, "sent": True, "arrive_day": int(r["arrive_day"]),
            "lines": [f"Your herald rides with the whole of what they came "
                      f"for; he should reach them in {n} day"
                      f"{'s' if n != 1 else ''}."]}


def prisoners_of_player(conn):
    """Every soul held by a title the player holds (or his realm top if
    he rules it) — the PRISONERS & HOSTAGES panel rows."""
    pid, tids = _player_and_titles(conn)
    if not tids:
        return []
    _p, top = _player_top(conn)
    holders = sorted(set(tids + ([top] if top else [])))
    out = []
    for cid, name, captor, wid, ransom, since in _rows(
            conn, "MATCH (c:Character)-[p:PRISONER_OF]->(t:TitleNode) "
                  "WHERE t.id IN $ids AND NOT coalesce(c.is_dead, false) "
                  "RETURN c.id, c.name, t.id, "
                  "p.war_id, coalesce(p.ransom, 0), "
                  "coalesce(p.since_day, 0) ORDER BY c.id",
            {"ids": holders}):
        from db import finance_model as _fm
        out.append({
            "cid": cid, "name": name or "a captive knight",
            "captor": captor, "war_id": wid,
            "line": f"{name or 'A captive knight'} is held under your "
                    f"roof; the ransom stands at "
                    f"{_fm.fmt_lsd(int(ransom))}.",
        })
    return out


def ransom_demand(conn, cid):
    """The lord asks a ransom. Since the dungeon (Realm Statecraft 2.4, D8)
    an INSTRUMENT by courier to his people, answered on arrival - routed
    through dungeon.apply_fate, the ONE door for a prisoner's fate."""
    from db import dungeon
    pid, _t = _player_and_titles(conn)
    if not dungeon.edge_of(conn, cid):
        return {"ok": False, "reason": "no such captive under your roof"}
    return dungeon.apply_fate(conn, pid, cid, "ransom")


def set_free(conn, cid):
    """Magnanimity: no coin, lasting regard (dungeon.apply_fate 'release':
    his opinion, his ruler's, the memory of it)."""
    from db import dungeon
    pid, _t = _player_and_titles(conn)
    if not dungeon.edge_of(conn, cid):
        return {"ok": False, "reason": "no such captive under your roof"}
    return dungeon.apply_fate(conn, pid, cid, "release")


def _send_captive_home(conn, cid):
    """Residency follows release: back to his own realm's seat fort (the
    lazy housing shape — the same node household souls live on before a
    castle materializes)."""
    try:
        if not _one(conn, f"MATCH (c:Character {{id: $c}}) WHERE "
                          f"{de.alive('c')} RETURN c.id", {"c": cid}):
            return   # no LOCATED_IN for a corpse (D1)
        ctx = WarContext(conn, 0)
        top = ctx.realm_of_character(cid)
        fort = _county_fort(conn, top) if top else None
        if fort:
            conn.execute("MATCH (c:Character {id: $c})-[r:LOCATED_IN]->"
                         "(:LocationNode) DELETE r", {"c": cid})
            conn.execute("MATCH (c:Character {id: $c}), "
                         "(l:LocationNode {id: $l}) "
                         "CREATE (c)-[:LOCATED_IN]->(l)",
                         {"c": cid, "l": fort})
    except Exception:
        pass


def pay_own_ransom(conn):
    """The captive player buys his own road home — his purse, now."""
    pid, _t = _player_and_titles(conn)
    if not pid:
        return {"ok": False, "reason": "no player"}
    from db import dungeon
    e = dungeon.edge_of(conn, pid)
    pr = (e[0], e[3]) if e else None   # the captor's DEMANDED price
    st = _load_state(conn)
    cap = st.get("captivity") or {}
    if not pr or not cap:
        return {"ok": False, "reason": "you are not held"}
    rec_p = (dungeon.load_state(conn).get("p") or {}).get(pid) or {}
    if str(cap.get("cause") or "") == "hostage" or str(rec_p.get("cause") or "") == "hostage":
        return {"ok": False, "reason": "you are held as a hostage under the terms of peace"}
    if dungeon.active_price_demand(conn, pid, include_riding=True) or dungeon.price_in_flight(conn, rec_p):
        return {"ok": False, "reason": "your captor has set a price on your freedom; answer their demand first"}
    captor, ransom = pr[0], int(pr[1])
    grow = _one(conn, "MATCH (c:Character {id: $c}) RETURN "
                      "coalesce(c.gold, 0)", {"c": pid})
    have = int(grow[0]) if grow else 0
    if have < ransom:
        return {"ok": False,
                "reason": "your purse cannot meet the asking"}
    purse.transfer(conn, (purse.CHAR, pid), (purse.TITLE, captor),
                   ransom, why="own_ransom")
    row = _one(conn, "MATCH (g:GameState) RETURN g.current_date")
    today = row[0].toordinal() if row and row[0] else 0
    cap["until_day"] = today   # the release pass frees him on this day
    st["captivity"] = cap
    _save_state(conn, st)
    try:
        from db import war_field as _wfd
        _wfd.captivity_release(conn, today, st, None)
        _save_state(conn, st)
    except Exception as exc:
        print(f"[war] own-ransom release deferred to the day pass: {exc}")
    return {"ok": True,
            "lines": ["The coin is counted twice and the gate opens "
                      "once. The road home is yours again, and lighter "
                      "by a ransom."]}


# ---------------------------------------------------------------------------
# M6 Battle Model v2 — the personal soldiering stat and the muster-side
# quality inputs. martial derives ONCE per soul from keyed dice + the
# genesis-static row (traits, roles, blood), then sticks: daily play and a
# jump materialize the same number, and later-life marks (Old Wound) are
# deliberately excluded — they would make the answer depend on WHEN it was
# first asked.
# ---------------------------------------------------------------------------

def martial_of(conn, cid):
    """The soul's soldiering, 0-20 — read, or derive-and-store on first ask.
    Delegates derivation to skills._derive (one table, one curve)."""
    if not cid:
        return 0
    row = _one(conn, "MATCH (c:Character {id: $c}) RETURN "
                     "coalesce(c.martial, -1), c.visible_traits, "
                     "c.hidden_traits, c.physical_traits, c.roles, "
                     "coalesce(c.is_noble, false)", {"c": cid})
    if not row:
        return 0
    if int(row[0] if row[0] is not None else -1) >= 0:
        return int(row[0])
    from db import skills as _skills
    m = _skills._derive(
        "martial", cid, (row[1] or []) + (row[2] or []) + (row[3] or []),
        row[4], bool(row[5]))
    try:
        conn.execute("MATCH (c:Character {id: $c}) SET c.martial = $m",
                     {"c": cid, "m": m})
    except Exception:
        pass   # a read-only path still gets the derived value
    return m


def _pick_commander(conn, top_ruler, knights):
    """The battle's commander: the best soldier among the ruler and his
    riding knights. Rank breaks ties — the ruler commands his own host
    unless a knight is plainly the better hand."""
    best_cid, best_key = "", (-1, -1, "")
    cands = sorted({c for c in [top_ruler] + list(knights) if c})
    for cid in cands:
        key = (martial_of(conn, cid), 1 if cid == top_ruler else 0, cid)
        if key > best_key:
            best_key, best_cid = key, cid
    return best_cid


def knight_martial_band(martial):
    """Martial band slug for a riding knight on the shared 5-band scale
    (`skills.BAND_SLUGS`: hopeless <=4: 0.10, green <=8: 0.15,
    seasoned <=12: 0.25, veteran <=16: 0.35, master >16: 0.45)."""
    from db import skills as _skills
    return _skills.band_slug(martial)


def knight_edge_of(conn, knight_cids):
    """Sum of riding knights' edge points (Knights P3 / Knights II K3): each
    riding knight's band points scale by `lance_strength / LANCE_REF`, sorted
    descending; the first 6 (KNIGHTS_HOST_CAP) count in full, and each knight
    past the 6th (i >= 6, 0-indexed) contributes pts * (6 / (i + 1))."""
    ids = [cid for cid in (knight_cids or []) if cid]
    if not ids:
        return 0.0
    from db import knights as _kn
    from db.manpower import LANCE_REF
    lmap = _kn.lance_strength_many(conn, ids) if conn is not None else {}
    pts = []
    for cid in ids:
        band_p = KNIGHT_BAND_PTS[knight_martial_band(martial_of(conn, cid))]
        ls = float(lmap[cid]) if float(lmap.get(cid) or 0.0) > 0.0 else float(LANCE_REF)
        pts.append(band_p * (ls / float(LANCE_REF)))
    pts.sort(reverse=True)
    total = 0.0
    for i, p in enumerate(pts):
        if i < KNIGHTS_HOST_CAP:
            total += p
        else:
            total += p * (float(KNIGHTS_HOST_CAP) / float(i + 1))
    return total


def host_knight_banners(conn, host):
    """Live banner weight of the knights riding with `host` (Knights II K3):
    round(HOUSEHOLD_KNIGHT_BANNERS * sum(lance_strength) / LANCE_REF) over
    `HostNode.knights`."""
    if not host:
        return 0
    raw = host.get("knights") if isinstance(host, dict) else None
    if not raw:
        return 0
    try:
        cids = json.loads(raw) if isinstance(raw, str) else list(raw)
    except Exception:
        cids = []
    if not cids:
        return 0
    from db import manpower
    return manpower.knight_banners_of(conn, cids)


def host_banners(conn, host):
    """Total live banners of `host`: its levy/company `banners` plus the live
    lance banner weight of the knights riding in `HostNode.knights`."""
    if not host:
        return 0
    base = max(0, int(host.get("banners") or 0))
    return base + host_knight_banners(conn, host)


def _quality_pts(ctx, contributions):
    """Training/tier of the men: banner-weighted average TITLE tier of the
    contributing realms — higher courts drill better men. The honest proxy
    until per-soul training exists; snapshotted onto the host at muster."""
    total = sum(contributions.values())
    if total <= 0:
        return 0.0
    w = sum(c * de.TIER_ORDER.get(
        ctx._title.get(t, ("Count", 0, 0, "", ""))[0], 1)
        for t, c in contributions.items())
    return round(max(0.0, min(QUALITY_CAP,
                              QUALITY_PER_TIER * (w / total - 1.0))), 3)


def _seat_marshal_bonus(conn, top):
    """The realm's marshal RAISES the host: his soldiering nudges every
    vassal's answer to the call (the commander FIGHTS it — one clean role
    each, no double-dipping). Resolved structurally at the top's seat, both
    housing shapes; most NPC forts staff lazily and yield no one — which is
    today's baseline, not a regression. Staffing is quasi-static, the same
    doctrine _levy_for already accepts, and the muster's host-PK guard
    makes the read once-only regardless."""
    try:
        from db.household_generator import role_key_of
        # A duke's or king's CAPITAL_LOCATION is a Duchy/Kingdom node, never a
        # county: county_of_title resolves his seat county (a count's own
        # county is unchanged). world-titles A11.
        from db import manpower as _mp_s
        seat_cid = _mp_s.county_of_title(conn, top)
        if not seat_cid:
            return 0.0
        forts = sorted(r[0] for r in _rows(
            conn, "MATCH (c:LocationNode {id: $c})-[:CONTAINS]->"
                  "(f:LocationNode) WHERE f.type = 'Fortification' "
                  "RETURN f.id", {"c": seat_cid}))
        for fort in forts:
            rows = _rows(
                conn,
                "MATCH (f:LocationNode {id: $fid})-[:CONTAINS]->"
                "(b:LocationNode)<-[:LOCATED_IN]-(c:Character) "
                "WHERE b.type = 'Structure' AND "
                f"{de.alive('c')} RETURN c.id, c.roles", {"fid": fort})
            rows += _rows(
                conn,
                "MATCH (f:LocationNode {id: $fid})<-[:LOCATED_IN]-"
                "(c:Character) "
                f"WHERE {de.alive('c')} RETURN c.id, c.roles", {"fid": fort})
            for cid, rr in sorted(rows):
                try:
                    if role_key_of(rr or []) == "marshal":
                        lo, hi = MARSHAL_MUSTER_CLAMP
                        return max(lo, min(
                            hi, (martial_of(conn, cid) - 7) / 2.0))
                except Exception:
                    continue
    except Exception:
        pass
    return 0.0


# ---------------------------------------------------------------------------
# Muster (M2a) — one keyed roll per vassal, banners deducted in one txn
# guarded by the host's deterministic PK; military_strength is finally live.
# ---------------------------------------------------------------------------

def _complete_muster(conn, ctx, war, side, day_ord):
    top = war["attacker_title"] if side == "attacker" else war["defender_title"]
    host_id = f"host_{war['id']}_{top}"
    if _one(conn, "MATCH (h:HostNode {id: $id}) RETURN h.id", {"id": host_id}):
        return
    top_ruler = ctx.ruler_of(top)
    pid, player_titles = _player_and_titles(conn)
    det_war = _det(war["detail"])
    summ = det_war.get("summons") or {}
    contributions, refused = {}, []
    marshal_up = _seat_marshal_bonus(conn, top)   # M6: the marshal raises the host
    p_top, p_cids_before, p_home_kn_banners = None, [], 0
    try:
        from db import manpower as _mp_m
        p_top, p_cids_before, _ = _mp_m._player_top_knight_cids(conn)
        if p_top and p_cids_before:
            p_home_kn_banners = _mp_m.knight_banners_of(conn, p_cids_before)
    except Exception:
        p_top, p_cids_before, p_home_kn_banners = None, [], 0
    # R1: a RAID musters a raiding party. The attacker's riders are his OWN
    # titles' men and his border county's (whence the riders cross); the
    # defender answers with his own titles' men and the raided county's. No
    # other vassal is called (and none refuses), no ally rides; every title
    # that rides sends RAID_SHARE, recorded in contributions and deducted
    # from its strength like any commit (the peace rides them home).
    raid = bool(det_war.get("raid"))
    raid_keys = set()
    try: from db import finance_engine as _fe_m; _fst_m = _fe_m._load_state(conn) or {}
    except Exception: _fst_m = {}
    unrest_map = _fst_m.get("unrest") or {}
    co_men_by_t = _company_men_by_title(conn, fstate=_fst_m) if (raid or det_war.get("private")) else {}
    if raid:
        if side == "defender":
            raid_keys.add(war["goal_title"])
        else:
            bp = ctx.border_pair(top, war["defender_title"])
            if bp:
                raid_keys.add(bp[0])
    foe_top = war["defender_title"] if side == "attacker" else war["attacker_title"]
    skip_rebel = set(ctx.members(foe_top)) if foe_top in ctx.members(top) else set()
    for t in ctx.members(top):
        if t in skip_rebel:
            continue
        strength_t = ctx._title.get(t, ("", 0, 0, "", ""))[2]
        if t == p_top and p_home_kn_banners > 0:
            strength_t = max(0, strength_t - p_home_kn_banners)
        if strength_t <= 0 and not (t == p_top and p_cids_before):
            continue
        own = t == top or (top_ruler and ctx.ruler_of(t) == top_ruler)
        if raid and not own and t not in raid_keys:
            continue   # a raid calls no banners: this vassal is not asked
        if raid and not own and t in player_titles and summ.get("title") != t:
            continue   # no summons rode to him: his men answer his word alone
        if raid and own:
            frac = RAID_SHARE
        elif own:
            # The top title empties its own fields — except in a PRIVATE
            # war, where a sworn lord musters at the ordinary share and
            # keeps a garrison behind his own walls (military options).
            # His OWN county is his demesne, not a vassal: it answers him
            # like the top title and is checked before the player's
            # summons branch, or a player-duke's own county refused his
            # muster (world-titles P3, 10-28).
            frac = COMMIT_FULL if det_war.get("private") else 1.0
        elif t in player_titles:
            # M5: the player's banners answer HIS word, never the dice.
            ans = summ.get("answer") if summ.get("title") == t else None
            if ans in ("answer_call", "send_banners"):
                frac = RAID_SHARE if raid else COMMIT_FULL
            else:
                if not ans and summ.get("title") == t \
                        and not summ.get("silence_marked"):
                    summ["silence_marked"] = True
                    det_war["summons"] = summ
                    conn.execute("MATCH (w:WarNode {id: $id}) "
                                 "SET w.detail = $d",
                                 {"id": war["id"],
                                  "d": json.dumps(det_war)})
                    _bump_opinion(conn, top_ruler, pid, SILENT_OPINION)
                    _journal(conn, pid,
                             "The muster closed without your banners. "
                             "Your liege marks the silence.",
                             f"summons_{war['id']}_silence")
                refused.append(t)
                continue
        elif raid:
            # The raided county's men (defender) or the border county the
            # riders cross from (attacker): no roll, they are at home.
            frac = RAID_SHARE
        else:
            v_ruler = ctx.ruler_of(t)
            # C8: a vassal in a RIPE depose plot against this liege will not ride; the liege marks it.
            try:
                from db import plot_depose as _pd_m
                plotting = _pd_m.refuses_muster(conn, t, top_ruler)
            except Exception as _pdx:
                print(f"[war] depose muster read skipped: {_pdx}")
                plotting = False
            if plotting or _bm_refuses_muster(conn, v_ruler, day_ord):
                if v_ruler:
                    _bump_opinion(conn, top_ruler, v_ruler, MUSTER_PLOT_OPINION)
                refused.append(t)
                continue
            op = ctx.opinion(v_ruler, top_ruler)
            fear = ctx.fear(v_ruler, top_ruler)
            respond_p = (MUSTER_BASE_P + max(-25.0, min(25.0, op / 2.0))
                         + fear / 4.0 + marshal_up)
            respond_p += _vassal_defense_bonus(conn, war, det_war, side, top, op)
            respond_p += _excomm_muster_penalty(conn, ctx, top, top_ruler, t, v_ruler)
            respond_p -= int(unrest_map.get(t) or 0) / 5.0
            # distance penalty waits for M4 — Tier-B hosts do not march yet
            roll = h01(f"muster|{war['id']}|{t}") * 100.0
            if roll < respond_p:
                frac = COMMIT_FULL
            elif roll < respond_p + 25.0:
                frac = COMMIT_HALF
            else:
                refused.append(t)
                continue
        if raid and ctx._title.get(t, ("",))[0] in ("Duke", "King", "Emperor"):
            # A realm title's strength holds its hired companies; none rides
            # a raid (and the peace takes none off the party's survivors).
            strength_t = max(0, strength_t - int(co_men_by_t.get(t) or 0))
        if not raid and det_war.get("private") and own and ctx._title.get(t, ("",))[0] in ("Duke", "King", "Emperor"):
            co_m = min(strength_t, int(co_men_by_t.get(t) or 0))
            commit = int((strength_t - co_m) * frac) + co_m
        else:
            commit = int(strength_t * frac)
        # M7 audit fix: ctx strengths snapshot at day-build — a SECOND
        # muster completing the same day (a king's war beside his fighting
        # duke's) would overdraw the shared counties negative. Clamp to the
        # LIVE residue; replay-identical (musters land in sorted war
        # order both modes), and conservation stays exact.
        if commit > 0:
            live = _one(conn, "MATCH (t:TitleNode {id: $t}) RETURN "
                              "coalesce(t.military_strength, 0)", {"t": t})
            live_levy = int(live[0]) if live else 0
            if t == p_top and p_home_kn_banners > 0:
                live_levy = max(0, live_levy - p_home_kn_banners)
            commit = min(commit, live_levy)
        if commit > 0:
            contributions[t] = commit
    # Realm Statecraft 3.2 (Argon F7): allies who joined BEFORE the muster
    # are mustered with the side - COMMIT_ALLY of every title of their realm,
    # exactly as join_side commits them after it. The allies list is re-read
    # from the row (the war dict may predate a call that landed today).
    ally_keys = {}
    try:
        al_row = _one(conn, "MATCH (w:WarNode {id: $id}) RETURN w.detail",
                      {"id": war["id"]})
        pre_allies = war_allies({"detail": al_row[0] if al_row else ""}, side)
    except Exception:
        pre_allies = []
    for a_top in ([] if raid else pre_allies):   # R1: no ally rides a raid
        got = _ally_commit(conn, ctx, a_top, contributions, pid)
        if got:
            ally_keys[a_top] = sorted(got)
            contributions.update(got)
    banners = sum(contributions.values())
    # Military options: the hired companies ride with the top's banners.
    # They are no part of any contribution (the levy pool already leaves
    # them out), so demobilize must not ride them home as levy either.
    companies = 0
    try:
        from db import finance_engine as _fe, finance_military as _fm
        companies = int(_fm.company_banners(_fe._load_state(conn), top) or 0)
    except Exception:
        companies = 0
    # A Duke's, King's or Emperor's companies are INSIDE his title's strength
    # (manpower.household_strength adds them, refresh_caps and sync_strength
    # write it), so the commit above already took their share: adding them again
    # counted every company twice (Argon, war-ambition P2 review 10-26; NPC
    # rulers now hire them). Only a Count's pool leaves them out.
    if companies and ctx._title.get(top, ("",))[0] in ("Duke", "King", "Emperor"):
        companies = 0
    if raid:
        # R1: the hired companies stay home from a raid (a raid is his own
        # men); they are no part of the party, so the peace rides none home.
        companies = 0
    banners += companies
    levy = _levy_for(conn, war["id"], contributions)
    kn_con = dict(contributions)
    # Final review F1: in a RAID the player-vassal who was never summoned
    # (not the top, not a riding border/raided county) sends no hall knights.
    if p_top and p_cids_before and p_top in ctx.members(top) \
            and p_top not in skip_rebel and p_top not in refused and p_top not in kn_con \
            and (not raid or p_top == top or p_top in raid_keys):
        kn_con[p_top] = 1
    knights = _levy_for(conn, war["id"], kn_con, roles=KNIGHT_ROLES,
                        cap=KNIGHTS_HOST_CAP, salt="knights", exclude=levy)
    # Knights II K3: knight banners stay OUT of HostNode.contributions (their
    # host component is computed live from HostNode.knights x lance_strength);
    # deduct the riding knights' banners from the player's top title facade so
    # TitleNode.military_strength matches manpower.sync_strength immediately.
    p_kn_deduct = 0
    if p_top and p_cids_before and knights:
        try:
            from db import manpower as _mp_d
            kn_set = set(knights)
            if any(c in kn_set for c in p_cids_before):
                p_cids_after = [c for c in p_cids_before if c not in kn_set]
                p_kn_deduct = max(
                    0,
                    p_home_kn_banners
                    - _mp_d.knight_banners_of(conn, p_cids_after),
                )
                if p_kn_deduct > 0:
                    live_p = _one(conn, "MATCH (t:TitleNode {id: $t}) RETURN "
                                        "coalesce(t.military_strength, 0)",
                                  {"t": p_top})
                    avail_p = max(0, (int(live_p[0]) if live_p else 0)
                                     - int(contributions.get(p_top, 0)))
                    p_kn_deduct = min(p_kn_deduct, avail_p)
        except Exception:
            p_kn_deduct = 0
    # M6: the battle's commander is the best soldier riding, not the crown
    # by default; his name and the host's drilled quality ride the detail.
    # Realm Statecraft 1.4: a lord who TOOK COMMAND before the muster (a
    # recorded claim on the war, never his presence) leads it himself.
    claim = det_war.get("command_claim") or {}
    if claim.get("side") == side and claim.get("cid") \
            and claim.get("cid") == top_ruler \
            and int(claim.get("day") or 0) <= day_ord:
        commander = claim["cid"]
    else:
        commander = _pick_commander(conn, top_ruler, knights)
    cname_row = _one(conn, "MATCH (c:Character {id: $c}) RETURN c.name",
                     {"c": commander}) if commander else None
    detail = {"refused": refused,
              "quality_pts": _quality_pts(ctx, contributions),
              "companies": companies,
              "commander_name": (cname_row[0] if cname_row else "")}
    if ally_keys:
        detail["ally_keys"] = ally_keys     # {ally_top: [the titles he sent]}
    # Realm Statecraft 1.4: the defender's host stands at its own seat (it
    # can march from there to lift a leaguer); the attacker keeps '' until
    # its march lands (the march reads '' as "at home"). Never NULL.
    home_loc = ""
    if side == "defender":
        home_loc = _county_fort(conn, top) or ""
        if raid:
            # R1: the defender's party rides to the raided county.
            home_loc = _county_fort(conn, war["goal_title"]) or home_loc

    conn.execute("BEGIN TRANSACTION")
    try:
        for t, commit in sorted(contributions.items()):
            conn.execute("MATCH (t:TitleNode {id: $t}) "
                         "SET t.military_strength = t.military_strength - $c",
                         {"t": t, "c": commit})
        if p_top and p_kn_deduct > 0:
            conn.execute("MATCH (t:TitleNode {id: $t}) "
                         "SET t.military_strength = t.military_strength - $c",
                         {"t": p_top, "c": p_kn_deduct})
        conn.execute(
            "CREATE (h:HostNode {id: $id, war_id: $w, owner_title: $top, "
            "side: $side, banners: $b, knights: $kn, levy: $lev, "
            "commander_cid: $cmd, contributions: $con, state: 'camped', "
            "loc_id: $loc, target_loc: '', journey_trip: '', siege_progress: 0, "
            "siege_supply: 0, garrison: 0, created_day: $d, detail: $det})",
            {"id": host_id, "w": war["id"], "top": top, "side": side,
             "loc": home_loc,
             "b": banners, "cmd": commander or "", "lev": json.dumps(levy),
             "kn": json.dumps(knights),
             "con": json.dumps(contributions), "d": day_ord,
             "det": json.dumps(detail)})
        conn.execute("COMMIT")
    except Exception as exc:
        try:
            conn.execute("ROLLBACK")
        except Exception:
            pass
        print(f"[war] muster for {host_id} rolled back: {exc}")
        return

    det_w = _det(war["detail"])
    name = det_w.get("atk_name") if side == "attacker" else det_w.get("def_name")
    line = f"The banners of {_strip(name or top)} are gathering."
    if raid:
        line = (f"Riders of {_strip(name or top)} are saddling for "
                f"{_strip(det_w.get('goal_name', 'the border'))}."
                if side == "attacker" else
                f"{_strip(name or top)} sends men to meet the raiders at "
                f"{_strip(det_w.get('goal_name', 'the border'))}.")
    if refused:
        line += (f" Not every vassal has answered — "
                 f"{ctx.title_name(refused[0])} keeps his banners at home.")
    _mint_event(conn, war, f"war_muster_{side}", day_ord, line)


def _ally_commit(conn, ctx, ally_top, existing, pid=None):
    """{title: banners} an ALLY sends (Realm Statecraft 3.2, Argon F7):
    COMMIT_ALLY of the live residue of every title in ctx.members(ally_top),
    his vassals included - the keys are COUNTY/realm titles, the shape
    manpower.away_banners and _make_peace's demobilization read. A title the
    host already holds is skipped; the player's own banners answer HIS word,
    never a call sent to someone else (the M5 doctrine) - unless he is the
    ruler of the ally's realm, whose answer this is."""
    out = {}
    ruler = ctx.ruler_of(ally_top)
    p_id, ptitles = _player_and_titles(conn)
    p_top, p_home_kn_banners = None, 0
    try:
        from db import manpower as _mp_a
        p_top, p_cids_before, _ = _mp_a._player_top_knight_cids(conn)
        if p_top and p_cids_before:
            p_home_kn_banners = _mp_a.knight_banners_of(conn, p_cids_before)
    except Exception:
        p_top, p_home_kn_banners = None, 0
    for t in ctx.members(ally_top):
        if t in existing:
            continue
        if t in ptitles and ruler != p_id:
            continue
        strength_t = ctx._title.get(t, ("", 0, 0, "", ""))[2]
        if t == p_top and p_home_kn_banners > 0:
            strength_t = max(0, strength_t - p_home_kn_banners)
        if strength_t <= 0:
            continue
        commit = int(strength_t * COMMIT_ALLY)
        live = _one(conn, "MATCH (t:TitleNode {id: $t}) RETURN "
                          "coalesce(t.military_strength, 0)", {"t": t})
        live_levy = int(live[0]) if live else 0
        if t == p_top and p_home_kn_banners > 0:
            live_levy = max(0, live_levy - p_home_kn_banners)
        commit = min(commit, live_levy)
        if commit > 0:
            out[t] = commit
    return out


def join_side(conn, war, side, ally_top, day_ord):
    """An ally takes a side (Realm Statecraft 3.2, Argon F7). The war's
    detail.allies = {"attacker": [tid], "defender": [tid]} records him.
    BEFORE the side's host stands he is only recorded and _complete_muster
    musters his banners with the side; AFTER it, his COMMIT_ALLY share is
    committed across ctx.members(ally_top) exactly as the muster does: the
    contributions JSON grows his county keys, the host's banners and the
    titles' military_strength move in ONE transaction, and the host's
    quality_pts is recomputed. Orders and terms stay the leader's (F8).
    Returns {ok, reason?, mustered, banners}. Idempotent per (side, ally)."""
    fresh = next((w for w in active_wars(conn) if w["id"] == war["id"]), None)
    if not fresh or fresh["status"] not in ("herald", "raging"):
        return {"ok": False, "reason": "the war is over", "banners": 0}
    if side not in ("attacker", "defender"):
        return {"ok": False, "reason": "no such side", "banners": 0}
    if _is_raid(fresh):
        # R1: a raid is a lord's own riders; no friend's banners join it.
        return {"ok": False, "reason": "a raid is no war to call friends to",
                "banners": 0}
    det = _det(fresh["detail"])
    raw = det.get("allies") or {}
    allies = {"attacker": list(raw.get("attacker") or []),
              "defender": list(raw.get("defender") or [])}
    if ally_top in allies[side]:
        return {"ok": True, "already": True, "banners": 0}
    if ally_top in (fresh["attacker_title"], fresh["defender_title"]) \
            or ally_top in allies["attacker"] + allies["defender"]:
        return {"ok": False, "reason": "he already stands in this war",
                "banners": 0}
    ctx = WarContext(conn, day_ord)
    names = det.get("ally_names") or {}
    names[ally_top] = _strip(ctx.title_name(ally_top))
    det["ally_names"] = names
    host = _hosts_of(conn, fresh["id"]).get(side)
    if not host or host["state"] == "disbanded":
        allies[side].append(ally_top)
        det["allies"] = allies
        conn.execute("MATCH (w:WarNode {id: $id}) SET w.detail = $d",
                     {"id": fresh["id"], "d": json.dumps(det)})
        return {"ok": True, "mustered": False, "banners": 0}
    try:
        con = json.loads(host["contributions"] or "{}")
    except Exception:
        con = {}
    pid, _pt = _player_and_titles(conn)
    got = _ally_commit(conn, ctx, ally_top, con, pid)
    if not got:
        return {"ok": False, "reason": "he has no banners to send",
                "banners": 0}
    merged = dict(con)
    merged.update(got)
    hdet = _det(host["detail"])
    hdet["quality_pts"] = _quality_pts(ctx, merged)
    keys = hdet.get("ally_keys") or {}
    keys[ally_top] = sorted(got)
    hdet["ally_keys"] = keys
    allies[side].append(ally_top)
    det["allies"] = allies
    total = sum(got.values())
    conn.execute("BEGIN TRANSACTION")
    try:
        for t, c in sorted(got.items()):
            conn.execute("MATCH (t:TitleNode {id: $t}) "
                         "SET t.military_strength = t.military_strength - $c",
                         {"t": t, "c": c})
        conn.execute("MATCH (h:HostNode {id: $id}) SET h.banners = h.banners + $b, "
                     "h.contributions = $con, h.detail = $det",
                     {"id": host["id"], "b": total, "con": json.dumps(merged),
                      "det": json.dumps(hdet)})
        conn.execute("MATCH (w:WarNode {id: $id}) SET w.detail = $d",
                     {"id": fresh["id"], "d": json.dumps(det)})
        conn.execute("COMMIT")
    except Exception as exc:
        try:
            conn.execute("ROLLBACK")
        except Exception:
            pass
        print(f"[war] ally {ally_top} joining {fresh['id']} rolled back: {exc}")
        return {"ok": False, "reason": "the banners could not be mustered",
                "banners": 0}
    return {"ok": True, "mustered": True, "banners": total}


def recall_host_titles(conn, war, host, departing_tids, *, as_ally=False, ctx=None, day_ord=None):
    """Safely recall `departing_tids` from `host` mid-war (vassal peel-off or ally exit).
    Removes contributions, pulls proportional live survivors, books prior combat dead
    via manpower.record_losses post-commit, restores TitleNode.military_strength,
    recomputes quality_pts, and strips ally top(s) from war.detail['allies'] if as_ally."""
    dep = {str(t) for t in (departing_tids or ()) if t}
    old_b = max(0, int((host or {}).get("banners") or 0))
    if not dep:
        return {"pulled": 0, "returned": 0, "dead": 0, "titles": [], "banners_left": old_b}
    side, hdet = (host or {}).get("side") or "", _det((host or {}).get("detail")) if host else {}
    akeys, atops = dict(hdet.get("ally_keys") or {}), set()
    if as_ally:
        for t in list(dep):
            atops.add(t); dep.update(akeys.get(t) or ())
    raw_c = (host or {}).get("contributions") if (host and host.get("state") != "disbanded") else None
    raw_map = dict(raw_c) if isinstance(raw_c, dict) else _det(raw_c)
    con = {str(t): int(v) for t, v in raw_map.items() if int(v or 0) > 0}
    moving = [t for t in sorted(con) if t in dep]
    wid = (war or {}).get("id")
    wrow = _one(conn, "MATCH (w:WarNode {id: $id}) RETURN w.detail", {"id": wid}) if wid else None
    wdet, w_dirty = _det(wrow[0] if wrow else (war or {}).get("detail")), False
    if as_ally and atops and side in ("attacker", "defender"):
        raw_al = wdet.get("allies") or {}
        n_al = [a for a in (raw_al.get(side) or []) if a not in atops]
        if n_al != list(raw_al.get(side) or []):
            wdet["allies"] = {"attacker": list(raw_al.get("attacker") or []),
                              "defender": list(raw_al.get("defender") or []), side: n_al}
            w_dirty = True
        lk = "atk_allies" if side == "attacker" else "def_allies"
        if isinstance(wdet.get(lk), list) and any(a in atops for a in wdet[lk]):
            wdet[lk], w_dirty = [a for a in wdet[lk] if a not in atops], True
    new_det_str = json.dumps(wdet) if w_dirty else None
    if not moving:
        if w_dirty:
            if wid:
                conn.execute("MATCH (w:WarNode {id: $id}) SET w.detail = $d", {"id": wid, "d": new_det_str})
            if isinstance(war, dict):
                war["detail"] = new_det_str
        return {"pulled": 0, "returned": 0, "dead": 0, "titles": [], "banners_left": old_b}
    total, comp_now, owner = sum(con.values()), _company_men_by_title(conn), host.get("owner_title") or ""
    orow = _one(conn, "MATCH (t:TitleNode {id: $t}) RETURN t.tier", {"t": owner}) if owner else None
    surv = old_b if (wdet.get("raid") or (orow and orow[0] in ("Duke", "King", "Emperor"))) else max(0, old_b - int(comp_now.get(owner) or 0))
    moving_tot = sum(con[t] for t in moving)
    want_pull = (min(moving_tot, surv, old_b) if moving_tot == total
                 else min(moving_tot, surv, old_b, int(round(surv * moving_tot / max(1, total)))))
    pulls = {t: min(con[t], (want_pull * con[t]) // max(1, moving_tot)) for t in moving}
    rem = want_pull - sum(pulls.values())
    for t in sorted(moving, key=lambda k: (-((want_pull * con[k]) % max(1, moving_tot)), -(con[k] - pulls[k]), k)):
        if rem <= 0: break
        if pulls[t] < con[t]: pulls[t] += 1; rem -= 1
    pulled, returns, losses = 0, [], []
    for t in moving:
        c = con.pop(t)
        pull = pulls[t]
        dead = int(round(max(0, c - pull) * FALLEN_DEAD_SHARE))
        back = c - dead; pulled += pull
        if back > 0: returns.append((t, back))
        if dead > 0: losses.append((t, dead))
    new_b = max(0, old_b - pulled)
    if akeys:
        akeys = {ak: [x for x in ts if x not in dep] for ak, ts in akeys.items() if ak not in atops}
        akeys = {ak: ts for ak, ts in akeys.items() if ts}
        if akeys: hdet["ally_keys"] = akeys
        else: hdet.pop("ally_keys", None)
    hdet["quality_pts"] = _quality_pts(ctx or WarContext(conn, 0), con) if con else 0.0
    conn.execute("BEGIN TRANSACTION")
    try:
        for t, back in returns:
            conn.execute("MATCH (t:TitleNode {id: $t}) SET t.military_strength = t.military_strength + $b", {"t": t, "b": back})
        conn.execute("MATCH (h:HostNode {id: $id}) SET h.banners = $b, h.contributions = $con, h.detail = $det",
                     {"id": host["id"], "b": new_b, "con": json.dumps(con), "det": json.dumps(hdet)})
        if w_dirty and wid:
            conn.execute("MATCH (w:WarNode {id: $id}) SET w.detail = $d", {"id": wid, "d": new_det_str})
        conn.execute("COMMIT")
    except Exception as exc:
        try: conn.execute("ROLLBACK")
        except Exception: pass
        print(f"[war] recall_host_titles for {host.get('id')} rolled back: {exc}")
        return {"pulled": 0, "returned": 0, "dead": 0, "titles": [], "banners_left": old_b}
    host["banners"], host["contributions"], host["detail"] = new_b, json.dumps(con), json.dumps(hdet)
    if w_dirty and isinstance(war, dict):
        war["detail"] = new_det_str
    if new_b == 0 and side == "attacker" and wid:
        sg = wdet.get("siege") or {}
        if sg.get("invest_day") and not sg.get("fallen_day"):
            lift_d = int(day_ord) if day_ord else (int(ctx.day_ord) if ctx and getattr(ctx, "day_ord", 0) else 0)
            if not lift_d:
                dr = _one(conn, "MATCH (g:GameState) RETURN g.current_date")
                lift_d = dr[0].toordinal() if dr and dr[0] else int(sg.get("invest_day") or 0)
            w_lift = dict(war, detail=json.dumps(wdet)) if isinstance(war, dict) else {"id": wid, "detail": json.dumps(wdet)}
            if _lift_siege(conn, w_lift, lift_d):
                if host.get("state") == "besieging":
                    host["state"] = "camped"
                if isinstance(war, dict):
                    fresh_w = _one(conn, "MATCH (w:WarNode {id: $id}) RETURN w.detail", {"id": wid})
                    war["detail"] = fresh_w[0] if fresh_w else json.dumps({**wdet, "siege": {}})
    if losses:
        try:
            from db import manpower
            mst = manpower.load_state(conn)
            for t, dead in losses:
                n, _tr, _c = _people_dead_of(conn, mst, t, dead, comp_now)
                if n > 0: manpower.record_losses(conn, mst, t, n)
            manpower.save_state(conn, mst)
        except Exception as exc: print(f"[war] recall_host_titles losses skipped: {exc}")
    return {"pulled": pulled, "returned": sum(b for _, b in returns), "dead": sum(d for _, d in losses),
            "titles": moving, "banners_left": new_b}


def _apply_unpaid_desertion(conn, war, host, day_ord, *, fin_state=None):
    """Weekly mid-war desertion when the host's lord has missed monthly wages; shrinks
    contributions proportionally (sum >= 1 while banners > 0) with 0 phantom combat dead."""
    if not host or host.get("state") == "disbanded": return 0
    owner, banners = host.get("owner_title") or "", int(host.get("banners") or 0)
    hdet = _det(host.get("detail"))
    if not owner or banners <= 0 or int(hdet.get("last_desert_day") or 0) >= int(day_ord): return 0
    from db import manpower as _mp_d
    missed = _mp_d.missed_wage_months(conn, owner, fin_state=fin_state)
    if missed <= 0: return 0
    desert = min(banners, max(1, int(round(banners * UNPAID_DESERT_RATE[min(missed, len(UNPAID_DESERT_RATE) - 1)]))))
    new_b, raw_c = max(0, banners - desert), host.get("contributions")
    con = {t: int(v) for t, v in (dict(raw_c) if isinstance(raw_c, dict) else _det(raw_c)).items() if int(v or 0) > 0}
    orig_len, total, shrunk = len(con), sum(con.values()), []
    cut = min(desert, max(0, total - 1) if new_b > 0 else total) if total > 0 else 0
    if cut > 0:
        cuts = {t: min(v, int(cut * v / total)) for t, v in con.items()}
        rem = cut - sum(cuts.values())
        for t in sorted(con, key=lambda k: (-(con[k] - cuts[k]), k)):
            if rem <= 0: break
            if con[t] - cuts[t] > 0: cuts[t] += 1; rem -= 1
        for t, d_t in cuts.items():
            if d_t > 0:
                con[t] -= d_t; shrunk.append(t)
                if con[t] <= 0: con.pop(t, None)
    if con and len(con) < orig_len: hdet["quality_pts"] = _quality_pts(WarContext(conn, day_ord), con)
    hdet["last_desert_day"] = int(day_ord)
    conn.execute("MATCH (h:HostNode {id: $id}) SET h.banners = $b, h.contributions = $con, h.detail = $det",
                 {"id": host["id"], "b": new_b, "con": json.dumps(con), "det": json.dumps(hdet)})
    host["banners"], host["contributions"], host["detail"] = new_b, json.dumps(con), json.dumps(hdet)
    if shrunk:
        try:
            mst, comp_now = _mp_d.load_state(conn), _company_men_by_title(conn)
            for t in sorted(set(shrunk)): _mp_d.sync_strength(conn, mst, t, company_men=int(comp_now.get(t) or 0))
        except Exception as exc: print(f"[war] unpaid desertion sync_strength skipped: {exc}")
    return desert


def _apply_vassal_fracture(conn, war, host, day_ord, *, fin_state=None, ctx=None):
    """Weekly mid-war vassal fracture recall (ripe depose, blackmail refusal, or op<=-45 with arrears>=1)."""
    if not host or host.get("state") == "disbanded": return []
    owner = host.get("owner_title") or ""
    if not owner or int(host.get("banners") or 0) <= 0: return []
    raw_c = host.get("contributions")
    con = {t: int(v) for t, v in (dict(raw_c) if isinstance(raw_c, dict) else _det(raw_c)).items() if int(v or 0) > 0}
    if not con: return []
    ally_set = {t for ts in (_det(host.get("detail")).get("ally_keys") or {}).values() for t in (ts or ())}
    ctx = ctx or WarContext(conn, int(day_ord))
    top_ruler, (pid, _) = ctx.ruler_of(owner), _player_and_titles(conn)
    from db import manpower as _mp_f
    missed, departing = int(_mp_f.missed_wage_months(conn, owner, fin_state=fin_state) or 0), []
    for t in sorted(con):
        vr = ctx.ruler_of(t) if (t != owner and t not in ally_set) else None
        if not vr or vr == top_ruler: continue
        try:
            from db import plot_depose as _pd_f
            ripe = bool(_pd_f.refuses_muster(conn, t, top_ruler))
        except Exception: ripe = False
        if ripe or _bm_refuses_muster(conn, vr, day_ord) or (vr != pid and missed >= 1 and ctx.opinion(vr, top_ruler) <= -45):
            departing.append(t)
    if not departing: return []
    rec = recall_host_titles(conn, war, host, departing, as_ally=False, ctx=ctx)
    if rec.get("pulled", 0) > 0 or rec.get("titles"):
        line = f"Disaffected vassal banners ({', '.join(ctx.title_name(t) for t in rec.get('titles') or departing)}) withdrew from the host of {ctx.title_name(owner)}."
        try:
            _mint_event(conn, war, f"war_vassal_fracture_{host['side']}", int(day_ord), line)
            if player_war_side(conn, war):
                from db import finance_engine as _fe_f, finance_sweep as _fsw_f
                fst = _fe_f._load_state(conn); _fsw_f.push_tiding(fst, line); _fe_f._save_state(conn, fst)
        except Exception as exc: print(f"[war] vassal fracture note skipped: {exc}")
    return list(rec.get("titles") or departing)


def muster_ids_of(conn, title_id=None, state=None):
    """Effective `muster_ids` for the player's military entry (Knights P3/K4).
    Default when unset: every knight at home on duty `'hall'`. Filtered to
    knights currently on the roster with duty `'hall'` and not out or recalled
    (never patrol, escort, with_lord, captive, recalled/returning, or already
    riding in a host)."""
    try:
        from db import knights, lieges, finance_engine as _fe
        pid, p_titles = _player_and_titles(conn)
        if not pid or not p_titles:
            return []
        top = title_id or lieges.top_title(conn, pid)
        if not top or top not in p_titles:
            top = lieges.top_title(conn, pid) or sorted(p_titles)[0]
        if state is None:
            state = _fe._load_state(conn)
        ros = knights.roster(conn, top, state=state)
        away = away_cids(conn)
        patrol_out = set(knights.patrol_out_map(conn).keys())
        free_hall = [
            k["cid"] for k in ros
            if k.get("duty") == "hall"
            and not k.get("out")
            and not k.get("recalled")
            and k["cid"] not in away
            and k["cid"] not in patrol_out
        ]
        m = ((state or {}).get("military") or {}).get(top) or {}
        if "muster_ids" not in m or m.get("muster_ids") is None:
            return free_hall
        want = set(m.get("muster_ids") or [])
        return [cid for cid in free_hall if cid in want]
    except Exception:
        return []


def set_muster_ids(conn, cids, title_id=None):
    """Persist `muster_ids` on the player's military entry (Knights P3/K4).
    Blocks selecting any knight not currently at home on duty `'hall'` (patrol,
    recalled/returning, escort, captive, with_lord, or already riding)."""
    from db import knights, lieges, finance_engine as _fe, finance_military as _fm
    pid, p_titles = _player_and_titles(conn)
    if not pid or not p_titles:
        return {"ok": False, "reason": "no player title"}
    top = title_id or lieges.top_title(conn, pid) or sorted(p_titles)[0]
    if top not in p_titles:
        return {"ok": False, "reason": "not your title"}
    trow = _one(conn, "MATCH (t:TitleNode {id: $t}) RETURN t.tier", {"t": top})
    tier = (trow[0] if trow and trow[0] else None) or "Count"
    fstate = _fe._load_state(conn)
    m = _fm.military_of(fstate, top, tier)
    ros = knights.roster(conn, top, state=fstate)
    away = away_cids(conn)
    patrol_out = set(knights.patrol_out_map(conn).keys())
    hall_cids = [
        k["cid"] for k in ros
        if k.get("duty") == "hall"
        and not k.get("out")
        and not k.get("recalled")
        and k["cid"] not in away
        and k["cid"] not in patrol_out
    ]
    if cids is None:
        m.pop("muster_ids", None)
    else:
        want = {str(x) for x in (cids or []) if x}
        m["muster_ids"] = [cid for cid in hall_cids if cid in want]
    _fe._save_state(conn, fstate)
    active = muster_ids_of(conn, top, state=fstate)
    return {"ok": True, "title_id": top,
            "muster_ids": list(m.get("muster_ids", active)),
            "active_muster_ids": active}


def _levy_for(conn, war_id, contributions, roles=LEVY_ROLES,
              cap=LEVY_HOST_CAP, salt="levy", exclude=()):
    """Named souls from each contributing COUNTY's own fortification — the
    faces behind the banner numbers (M2b levy; M3 knights via roles/salt).
    Never the player, never anyone already away with another host. Keyed
    picks over sorted cids, so replays choose the same men. NB: not
    _seat_for (a title's ceremonial seat dodges the player's castle by
    design — the levy must NOT: your realm musters, your own guards march).
    Only staffed forts yield anyone (most staff lazily); the caps keep
    demography safe either way."""
    try:
        from db.household_generator import role_key_of
    except Exception:
        return []
    already = away_cids(conn) | set(exclude)
    picked = []
    is_knights = (salt == "knights" or roles == KNIGHT_ROLES)
    state = None
    p_set = set()
    if is_knights:
        # (finances II: the retinue/drill/walls placeholder)
        from db import finance_engine as _fe, finance_military as _fm
        state = _fe._load_state(conn)
        _pid, _ptitles = _player_and_titles(conn)
        p_set = set(_ptitles or [])
        if p_set and any(t in p_set and int(contributions.get(t, 0)) > 0
                         for t in (contributions or {})):
            for cid in muster_ids_of(conn, state=state):
                if cid not in already and cid not in picked:
                    picked.append(cid)
                    already.add(cid)
    for t in sorted(contributions):
        if is_knights and t in p_set:
            continue
        if len(picked) >= cap:
            break
        # A count's men come from his county's fort; dukes and kings raise
        # their demesne through those same counties, so tops contribute no
        # separate levy of their own here. (NB: 'seat', not 'cap' — cap is
        # the parameter, and shadowing it cost a probe run once already.)
        seat = _one(conn, "MATCH (t:TitleNode {id: $t})-[:CAPITAL_LOCATION]->"
                          "(l:LocationNode) RETURN l.id, l.type", {"t": t})
        if not seat or seat[1] != "County":
            continue
        forts = sorted(r[0] for r in _rows(
            conn, "MATCH (c:LocationNode {id: $c})-[:CONTAINS]->"
                  "(f:LocationNode) WHERE f.type = 'Fortification' "
                  "RETURN f.id", {"c": seat[0]}))
        elig = []
        for fort in forts:
            # Both housing shapes: souls in Structures under the fort (a
            # materialized castle) AND souls directly on the Fortification
            # node (lazy pre-materialization households live there).
            rows = _rows(
                conn,
                "MATCH (f:LocationNode {id: $fid})-[:CONTAINS]->"
                "(b:LocationNode)<-[:LOCATED_IN]-(c:Character) "
                "WHERE b.type = 'Structure' AND "
                f"{de.alive('c')} RETURN c.id, c.roles", {"fid": fort})
            rows += _rows(
                conn,
                "MATCH (f:LocationNode {id: $fid})<-[:LOCATED_IN]-"
                "(c:Character) "
                f"WHERE {de.alive('c')} RETURN c.id, c.roles", {"fid": fort})
            for cid, rr in rows:
                rr = rr or []
                if "Player" in rr:
                    continue
                if cid in already or cid in picked or cid in elig:
                    continue
                try:
                    if role_key_of(rr) in roles:
                        elig.append(cid)
                except Exception:
                    continue
        elig.sort()
        lo, hi = LEVY_PER_FORT
        n = lo + int(h01(f"{salt}|{war_id}|{t}") * (hi - lo + 1))
        n = min(n, hi, len(elig), cap - len(picked))
        if is_knights:
            # (finances II: the retinue/drill/walls placeholder)
            n = min(n, max(0, _fm.knight_cap(state, t, default=hi) - _fm.men_away(state, t)))
        picked.extend(elig[:n])
    return picked


def away_cids(conn):
    """Every soul currently away with a live host — consumed by the drama
    roster so the table shows their empty stools."""
    out = set()
    try:
        for lev, kn in _rows(conn, "MATCH (h:HostNode) WHERE h.state <> "
                                   "'disbanded' RETURN h.levy, h.knights"):
            for blob in (lev, kn):
                try:
                    out |= set(json.loads(blob or "[]"))
                except Exception:
                    pass
    except Exception:
        pass
    return out


def _hosts_of(conn, war_id):
    """EVERY field any caller reads — the twice-learned lesson: a KeyError
    inside a guarded pass is a silent no-op, not a crash."""
    keys = ("id", "side", "owner_title", "banners", "contributions", "state",
            "detail", "levy", "knights", "loc_id", "journey_trip",
            "target_loc", "commander_cid", "created_day")
    out = {}
    for r in _rows(conn,
                   "MATCH (h:HostNode) WHERE h.war_id = $w RETURN h.id, "
                   "h.side, h.owner_title, h.banners, h.contributions, "
                   "h.state, h.detail, h.levy, h.knights, h.loc_id, "
                   "h.journey_trip, h.target_loc, h.commander_cid, "
                   "h.created_day ORDER BY h.id",
                   {"w": war_id}):
        row = dict(zip(keys, r))
        out[row["side"]] = row
    return out


def _upkeep_quote(conn, top, banners, mult=1.0):
    """(amount, broke_after) — a week of bread and shoes for the banners."""
    charge = int(math.ceil(banners / 100.0 * WAR_CHEST_UPKEEP * 7 * float(mult)))
    row = _one(conn, "MATCH (t:TitleNode {id: $t}) "
                     "RETURN coalesce(t.gold, 0)", {"t": top})
    gold = int(row[0]) if row else 0
    # Finding 15: a negative treasury must never ADD gold back to the title.
    amt = max(UPKEEP_FLOOR, min(gold, charge))
    return amt, (gold - amt) <= 0


def _side_upkeep(conn, war, host, side, day_ord=0, upkeep_mult=1.0):
    """(charge, broke) for one side's host this week (Realm Statecraft 3.2,
    Argon F8; Epic F1-B: 1.5x overdue feudal service after 40 days)."""
    leader = war["attacker_title"] if side == "attacker" else war["defender_title"]
    banners = int(host["banners"])
    days_out = (int(day_ord) - int(host.get("created_day") or 0)) if day_ord and host.get("created_day") else 0
    mult = (FEUDAL_OVERDUE_MULT if days_out > FEUDAL_SERVICE_DAYS else 1.0) * float(upkeep_mult)

    def _quote(top, b):
        m_eff = mult * (1.0 - _stewardship_disc(conn, top))
        if abs(m_eff - 1.0) < 1e-9:
            return _upkeep_quote(conn, top, b)
        try:
            return _upkeep_quote(conn, top, b, mult=m_eff)
        except TypeError as exc:
            if "mult" not in str(exc):
                raise
            amt, bk = _upkeep_quote(conn, top, b)
            return int(math.ceil(amt * float(m_eff))), bk

    keys = _det(host.get("detail")).get("ally_keys") or {}
    if not keys:
        if isinstance(war, dict) and "_broke_allies" in war: war["_broke_allies"].pop(side, None)
        return _quote(leader, banners)
    try:
        raw = host.get("contributions")
        con = json.loads(raw) if isinstance(raw, str) else (raw or {})
    except Exception:
        con = {}
    total = sum(int(v) for v in con.values()) or 1
    charge, left, broke_allies = {}, banners, []
    for ally in sorted(keys):
        share = sum(int(con.get(t) or 0) for t in keys[ally]) / float(total)
        b = min(left, int(round(banners * share)))
        left -= b
        amt, bk = _quote(ally, b)
        if bk and b > 0:
            broke_allies.append(ally)
        if amt:
            charge[ally] = charge.get(ally, 0) + amt
    amt, broke = _quote(leader, left)
    if amt:
        charge[leader] = charge.get(leader, 0) + amt
    if isinstance(war, dict):
        war.setdefault("_broke_allies", {})[side] = broke_allies
    return charge, broke


def _charge_items(charge, default_top):
    """[(payer_top, amount > 0)] from a charge that is an int (the leader
    pays all) or a {payer: amount} split."""
    if isinstance(charge, dict):
        return [(t, int(a)) for t, a in sorted(charge.items()) if int(a) > 0]
    return [(default_top, int(charge))] if charge else []


def _bread_county(conn, war, host, day_ord, liege_map):
    """The county whose folk bake and carry this host's bread this week - the county `hosts_eat`
    draws the host's food from - or "" when the host stands in ENEMY land (it forages there: no
    purchase, so no coin changes hands) or no county can be found."""
    try:
        from db import econ_war as ew
        geo = ew._ensure_geo(conn, extra_locs=[host.get("loc_id"), host.get("target_loc")])
        cid = ew._host_county(host, war, day_ord, geo)
        if not cid or ew._is_enemy_county(cid, host, war, geo, liege_map):
            return ""
        return str(cid)
    except Exception as exc:
        print(f"[war] bread county for host {host.get('id')} unknown: {exc}")
        return ""


def _bread_plan(conn, war, ha, hd, charge_a, charge_d, day_ord, *, enemy_scaled=False):
    """The week's bread as [(payer_top, pence, county)], its coin going to the folk of the county
    the host eats from (was: burned). A host in enemy land pays ENEMY_TERRITORY_UPKEEP_MULT to its
    home seat's folk (shoes/supply train, 100% coin-conserving). A world whose econ state keeps no
    such county (an unseeded one) has no folk to pay: the old debit stands there, county None.
    -> {"items": [...], "st": the econ state the credits will land in}."""
    plan = {"items": [], "st": None}
    jobs = [(host, _charge_items(charge, lead)) for host, charge, lead in
            ((ha, charge_a, war["attacker_title"]), (hd, charge_d, war["defender_title"]))]
    if not any(items for _h, items in jobs):
        return plan
    st = None
    liege_map = {}
    try:
        from db import econ as _econ, econ_war as ew
        st = _econ.load(conn)
        liege_map, _holders = ew._political_maps(conn)
    except Exception as exc:
        print(f"[war] bread plan for {war['id']}: no econ state ({exc})")
    folk = (st or {}).get("counties") or {}
    for host, items in jobs:
        if not items:
            continue
        county = _bread_county(conn, war, host, day_ord, liege_map) if folk else None
        if county == "":
            from db import manpower as _mp_b
            e_mult = 1.0 if enemy_scaled else ENEMY_TERRITORY_UPKEEP_MULT
            fb_c = _county_of(conn, _host_home(conn, host))
            if fb_c not in folk:
                fb_c = None
            for payer, amt in items:
                paid_amt = int(round(amt * e_mult)) if e_mult < 1.0 else int(amt)
                if paid_amt > 0:
                    hc = _mp_b.county_of_title(conn, payer)
                    plan["items"].append((payer, paid_amt, hc if (hc and hc in folk) else fb_c))
            continue
        if county is not None and county not in folk:
            county = None
        scale = 1.0
        if county is not None and county in folk:
            avail_pd = _econ.food_pd((folk[county].get("stock") or {}))
            if avail_pd <= 0:
                continue                               # empty friendly store: never pay bread coin while host starves
            need_pd = max(1, int(host.get("banners") or 0)) * 7
            if avail_pd < need_pd:
                scale = float(avail_pd) / float(need_pd)
        for payer, amt in items:
            paid_amt = int(round(amt * scale)) if scale < 1.0 else int(amt)
            if paid_amt > 0:
                plan["items"].append((payer, paid_amt, county))
    if any(c for _p, _a, c in plan["items"]):
        plan["st"] = st
    return plan


def _debit_bread(conn, plan):
    """Kept for its callers and probes, and does nothing now: the titles' side of the week's bread
    is struck by `_credit_bread`, as ONE purse.transfer from the paying title to the folk, so no
    coin is ever debited here and credited from nowhere (the balance sim saw a mint)."""
    return


def _credit_bread(conn, plan):
    """The week's bread, AFTER the week's own write committed: each payer title -> the folk of
    the county the host eats from (purse.transfer; the econ state is a big string: never
    rewritten inside a transaction that may roll back). The war pass holds no econ state of its
    own, so the plan's own load is the one saved here. A county-less item (an unseeded world)
    leaves the map: title -> None, the old debit. A crash between the commit and this transfer
    costs the folk one week's bread, no coin is minted or burnt; the week's last_campaign_day
    guard stops a replay from charging it twice. partial: a chest drained since the quote pays
    what it holds."""
    st = plan.get("st")
    try:
        from db import econ as _econ, purse as _purse
        paid = False
        for payer, amt, county in plan["items"]:
            if county and isinstance(st, dict):
                _purse.transfer(conn, (_purse.TITLE, payer), (_purse.FOLK, county), int(amt),
                                "the host's bread", partial=True, econ_st=st)
                paid = True
            else:
                _purse.transfer(conn, (_purse.TITLE, payer), None, int(amt),
                                "the host's bread", partial=True)
        if paid:
            _econ.save(conn, st)
    except Exception as exc:
        print(f"[war] bread credit skipped: {exc}")


def _manpower_week(conn, state, day_ord):
    """The fields refill — from the PEOPLE (military options; this replaced
    M2a's weekly 1%-of-deficit refill toward a genesis cap). Once a week the
    facade column of every title is re-read from the county's men in arms
    less the banners away with a live host; the people themselves grow and
    drift in manpower.month_step, run by the finance sweep. Idempotent
    inside manpower (one sync per week)."""
    if day_ord % 7 != REPLENISH_WEEKDAY:
        return
    try:
        from db import manpower
        mst = manpower.load_state(conn)
        manpower.ensure_all(conn, mst)
        manpower.week_step(conn, mst, day_ord, _company_men_by_title(conn))
        manpower.save_state(conn, mst)
    except Exception as exc:
        print(f"[war] manpower week skipped: {exc}")


# ---------------------------------------------------------------------------
# The weekly campaign, resolved by Battle Model v2 (M6): three keyed phases
# (charge / press / break) decide every field. From M2a the fighting power
# is the HOST's banners (the realm's residue is the garrison pool), upkeep
# is charged in the same transaction, and battles cost banners. The
# last_campaign_day guard makes crash-replays no-ops. ONE code path —
# resolve_battle + _commit_battle — serves the inline weekly roll, the
# witnessed vignette, and the day-late sweep, all with the same day keys,
# so engagement can never change the dice.
# ---------------------------------------------------------------------------

def battle_math(war_id, day_ord, banners_a, banners_d, edge_a, edge_d, *, morale_delta=0.0):
    """The pure heart of the model — no reads, no writes, probe-sweepable.
    Numbers keep their old weight (power = f(banner ratio), +/-8); the tactical
    edge is clamped to +/-EDGE_CLAMP; morale/supply shock (morale_delta) is
    clamped separately to +/-MORALE_CLAMP; three keyed phase rolls are the dice.
    Summed margins clamp back into today's step envelope so every downstream
    contract holds."""
    ratio = banners_a / max(1, banners_d)
    adv = ratio / (ratio + 1.0)
    power = (adv - 0.5) * 16
    edge = max(-EDGE_CLAMP, min(EDGE_CLAMP, edge_a - edge_d))
    m_shift = max(-MORALE_CLAMP, min(MORALE_CLAMP, float(morale_delta or 0.0)))
    base = (power + edge + m_shift) / 3.0
    phases, rout, m12 = [], False, 0.0
    for n in (1, 2, 3):
        if n == 3 and rout:
            m = base + (PURSUIT_PTS if m12 > 0 else -PURSUIT_PTS)
            kind = "pursuit"   # the beaten side is already running
        else:
            luck = (h01(f"phase|{war_id}|{day_ord}|{n}|a")
                    - h01(f"phase|{war_id}|{day_ord}|{n}|d")) * PHASE_DICE
            m = base + luck
            kind = ("charge", "press", "break")[n - 1]
        phases.append({"n": n, "kind": kind, "m": round(m, 3)})
        if n == 2:
            m12 = phases[0]["m"] + phases[1]["m"]
            rout = abs(m12) >= ROUT_MARGIN
    raw = sum(p["m"] for p in phases)
    step = int(round(max(-float(STEP_CLAMP), min(float(STEP_CLAMP), raw))))
    out = {"power": round(power, 3), "edge": round(edge, 3),
           "phases": phases, "raw": round(raw, 3), "rout": rout,
           "step": step}
    if m_shift:
        out["morale"] = round(m_shift, 3)
    return out


def _player_facts(det, day_ord, conn=None, war=None):
    """The recorded facts, never presence queries: which side the player's
    banners serve, and what he has ALREADY DONE today (an oration given,
    standing with the host). Facts from other days never leak in — the
    ledger only ever learns idempotent keyed deeds."""
    summ = det.get("summons") or {}
    if summ and summ.get("answer") in ("answer_call", "send_banners"):
        side = summ.get("side") or ""
    elif not summ and conn is not None and war is not None:
        side = player_war_side(conn, war, det) or ""
    elif conn is not None and war is not None:
        side = _player_belligerent(conn, war) or ""
    else:
        return {}
    if not side:
        return {}
    out = {"side": side}
    orat = det.get("oration") or {}
    if int(orat.get("day") or -1) == day_ord and orat.get("band"):
        out["oration"] = orat.get("band")
    stn = det.get("station") or {}
    if int(stn.get("day") or -1) == day_ord and stn.get("place"):
        out["station"] = stn.get("place")
    pres = det.get("present") or {}
    if int(pres.get("day") or -1) == day_ord:
        out["present"] = True
    dest = det.get("destrier") or {}
    if int(dest.get("day") or -1) == day_ord and float(dest.get("bonus") or 0.0) > 0.0:
        out["destrier"] = min(0.5, float(dest.get("bonus") or 0.0))
    return out


def _clock_date_min(conn, day_ord=None, now_min=None):
    if day_ord:
        return _date_cls.fromordinal(int(day_ord)), (int(now_min) % 1440 if now_min is not None else 720)
    row = _one(conn, "MATCH (g:GameState) RETURN g.current_date, g.current_time ORDER BY g.id LIMIT 1") if conn is not None else None
    gd = row[0] if (row and row[0]) else _date_cls(1066, 10, 14)
    if isinstance(gd, str): gd = _date_cls.fromisoformat(gd[:10])
    gm = (int(now_min) % 1440) if now_min is not None else (int(row[1]) % 1440 if (row and row[1] is not None) else 720)
    return gd, gm

def _effective_commander_martial(conn, cid, day_ord=None, now_min=None):
    """Effective commander martial (read-only over conditions, Drunk, Blind, age); never mutates c.martial."""
    base = martial_of(conn, cid)
    if not cid or conn is None: return max(0, int(base))
    pen = 0
    try: from db import conditions as _cond; pen += abs(int(_cond.roll_penalty(_cond.conditions_of(conn, cid)) or 0))
    except Exception: pass
    try:
        row = _one(conn, "MATCH (c:Character {id: $c}) RETURN c.dob, c.physique, c.visible_traits, c.hidden_traits, c.physical_traits, c.temp_traits", {"c": cid})
    except Exception:
        row = None
    if row:
        gd, gm = _clock_date_min(conn, day_ord, now_min)
        if "Blind" in ((row[2] or []) + (row[3] or []) + (row[4] or [])): pen += 6
        try:
            raw_tt = (json.loads(row[5]) if isinstance(row[5], str) and row[5] else (row[5] if isinstance(row[5], list) else [])) or []
            if isinstance(raw_tt, list):
                abs_now = gd.toordinal() * 1440 + gm
                if any(isinstance(t, dict) and t.get("trait") == "Drunk" and (int(t.get("until_min") or 0) <= 0 or int(t.get("until_min") or 0) > abs_now) for t in raw_tt):
                    pen += 2
        except Exception: pass
        if row[0] is not None:
            try:
                dob = _date_cls.fromisoformat(row[0][:10]) if isinstance(row[0], str) else row[0]
                age = max(0, gd.year - dob.year - ((gd.month, gd.day) < (dob.month, dob.day)))
                try:
                    from db import vampire as _vamp
                    if _vamp.is_vampire(row[3]): age = int(_vamp.apparent_age(row[1], age))
                except Exception: pass
                pen += 4 if age >= 75 else (2 if age >= 65 else 0)
            except Exception: pass
    return max(0, int(base) - int(pen))

def _county_terrain(conn, loc_id):
    if conn is None or not loc_id: return False, False
    row = _one(conn, "MATCH (l:LocationNode {id: $id}) RETURN l.blob", {"id": _county_of(conn, loc_id) or loc_id})
    b = _det(row[0]) if row else {}
    return bool(b.get("has_mountain")), bool(b.get("has_river"))

def _seat_best_skill(conn, title_id, skill_name, roles=(), extra_cids=()):
    if conn is None or (not title_id and not extra_cids): return 8
    cids = [str(c) for c in (extra_cids or ()) if c]
    rrow = _one(conn, f"MATCH (c:Character)-[:HOLDS_TITLE]->(t:TitleNode {{id: $t}}) WHERE {de.alive('c')} RETURN c.id ORDER BY c.id LIMIT 1", {"t": title_id}) if title_id else None
    ruler = str(rrow[0]) if (rrow and rrow[0]) else ""
    if ruler: cids.append(ruler)
    if ruler and roles:
        try:
            from db import dungeon as _dng, officer_missions as _om
            cids.extend(str(oc) for r in roles if (oc := _om.seat_holder(conn, ruler, r)) and not _dng.held(conn, oc))
        except Exception: pass
    try: from db import skills as _sk; return max((int(_sk.skill_of(conn, c, skill_name)) for c in dict.fromkeys(cids)), default=8)
    except Exception: return 8

def _sortie_intrigue_bonus(conn, title_id, wall_holder=""):
    return min(0.12, max(0.0, (_seat_best_skill(conn, title_id, "intrigue", ("captain",), (wall_holder,)) - 8) * 0.015))

def _siege_learning_bonus(conn, title_id, cmd_cid=""):
    return min(0.10, max(0.0, (_seat_best_skill(conn, title_id, "learning", ("steward", "chaplain", "marshal"), (cmd_cid,)) - 8) * 0.01))

def _stewardship_disc(conn, title_id):
    return min(0.12, max(0.0, (_seat_best_skill(conn, title_id, "stewardship", ("steward",)) - 8) * 0.01))

def _fort_moat_palisade(conn, fort_id):
    """Zero-shapely wet moat & timber palisade lookup via load_cached_plan else hash fallback."""
    if not fort_id: return {"moat": False, "palisade": False}
    try:
        from db import castle_plan as _cp
        plan = _cp.load_cached_plan(fort_id)
        if isinstance(plan, dict):
            return {"moat": bool((plan.get("style") or {}).get("moat")), "palisade": bool(plan.get("palisade")) or not bool(plan.get("curtain"))}
    except Exception: pass
    try: row = _one(conn, "MATCH (l:LocationNode {id: $id}) RETURN l.blob", {"id": fort_id}) if conn is not None else None; b = _det(row[0]) if row else {}
    except Exception: b = {}
    moat = bool(b["moat"]) if "moat" in b else (h01(f"fort_moat|{fort_id}") < 0.35)
    pal = bool(b["palisade"]) if "palisade" in b else (not bool(b["walled_at_birth"]) if "walled_at_birth" in b else h01(f"fort_palisade|{fort_id}") < 0.50)
    return {"moat": moat, "palisade": pal}

def _damage_wall_work(conn, goal_t, fort_id, town_stage, town_loc="", drop=40):
    if conn is None: return None
    key = "town_walls" if town_stage else "walls"
    try: from db import manpower as _mp_d; c_tid = _mp_d.county_of_title(conn, goal_t) if goal_t else ""
    except Exception: c_tid = ""
    c_fort = _county_of(conn, town_loc or fort_id) if town_stage else _county_of(conn, fort_id)
    lids = dict.fromkeys(x for x in (
        (town_loc, c_fort or c_tid) if town_stage
        else ((c_fort, fort_id) if c_fort else (c_tid, fort_id, _county_fort(conn, goal_t) if goal_t else ""))
    ) if x)
    for lid in lids:
        try:
            row = _one(conn, "MATCH (l:LocationNode {id: $id}) RETURN l.blob", {"id": lid})
            blob = _det(row[0]) if row else {}
            built = (blob.get("works") or {}).get("built")
            if not isinstance(built, dict) or key not in built: continue
            rec = built[key]
            if isinstance(rec, dict): rec["condition"] = max(0, (100 if rec.get("condition") is None else int(rec["condition"])) - int(drop))
            elif rec: built[key] = {"condition": max(0, 100 - int(drop))}
            else: continue
            conn.execute("MATCH (l:LocationNode {id: $id}) SET l.blob = $b", {"id": lid, "b": json.dumps(blob)})
            return int(built[key]["condition"])
        except Exception: continue
    return None


def _battle_commander(conn, host, day_ord=None, now_min=None):
    """The commander this week: the mustered pick if he still stands, else
    the best living knight — a pure read of replay-identical facts (deaths
    and captures land the same under daily play and jumps)."""
    def _standing(cid):
        if not cid:
            return False
        if not _one(conn, f"MATCH (c:Character {{id: $c}}) "
                          f"WHERE {de.alive('c')} RETURN c.id", {"c": cid}):
            return False
        if _one(conn, "MATCH (c:Character {id: $c})-[:PRISONER_OF]"
                      "->(t:TitleNode) RETURN t.id ORDER BY t.id LIMIT 1", {"c": cid}):
            return False
        try:
            from db import conditions as _cond
            if _cond.worst_sev(_cond.conditions_of(conn, cid)) >= 4: return False
        except Exception: pass
        return True
    cmd = host.get("commander_cid") or ""
    if _standing(cmd):
        return cmd
    try:
        knights = sorted(json.loads(host.get("knights") or "[]"))
    except Exception:
        knights = []
    best, best_key = "", (-1, "")
    for cid in knights:
        if not _standing(cid):
            continue
        key = (_effective_commander_martial(conn, cid, day_ord=day_ord, now_min=now_min), cid)
        if key > best_key:
            best_key, best = key, cid
    return best


def _host_edge(conn, host, is_defender, facts, raid=False, *, battle_loc="", day_ord=None, now_min=None):
    """One side's edge points: drilled quality (muster snapshot), knights
    still riding (attrition feeds back), the commander's martial hand, and
    morale — all of it ledger facts."""
    hdet = _det(host.get("detail"))
    edge = float(hdet.get("quality_pts") or 0.0)
    # (finances II: the retinue/drill/walls placeholder)
    from db import finance_engine as _fe, finance_military as _fm
    state = _fe._load_state(conn)
    try:
        raw_con = host.get("contributions")
        con = json.loads(raw_con) if isinstance(raw_con, str) else (raw_con or {})
    except Exception:
        con = {}
    # A MIXED host (an ally's banners in it, Realm Statecraft 3.2 F7) is the
    # leader's: the drill and the seat's works are his, never a lone county's.
    tid = list(con.keys())[0] if len(con) == 1 and not hdet.get("ally_keys") \
        else host.get("owner_title")
    edge += _fm.drill_edge(state, tid)
    # Military options: drilled companies and the seat's war works
    # (muster yard, armoury) sharpen the whole host — a table, not a branch.
    if not raid:   # F3: the hired companies stayed home from a raid
        edge += float(_fm.company_edge(state, host.get("owner_title")) or 0.0)
    edge += float(_county_adders(conn, host.get("owner_title")).get("levy_edge") or 0.0)
    try:
        kn_cids = json.loads(host.get("knights") or "[]")
    except Exception:
        kn_cids = []
    edge += knight_edge_of(conn, kn_cids)
    b_loc = battle_loc or (facts or {}).get("battle_loc") or host.get("loc_id") or ""
    cmd = _battle_commander(conn, host, day_ord=day_ord, now_min=now_min)
    if cmd:
        edge += _effective_commander_martial(conn, cmd, day_ord=day_ord, now_min=now_min) / MARTIAL_DIV
        try:
            from db import witch_craft as _wc
            hpen = int(_wc.hex_penalty_for(conn, cmd) or 0)
            if hpen < 0: edge += hpen / 10.0
        except Exception: pass
        try:
            from db import vampire as _vamp, vampire_sun as _vsun
            if _vamp.is_vampire_cid(conn, cmd):
                gd, gm = _clock_date_min(conn, day_ord, now_min)
                if raid and not _vsun.sun_up(gd, gm): edge += 1.5
                elif not raid and _vsun.sun_up(gd, gm) and not _vsun.sky_sheltered(conn, b_loc or _county_fort(conn, host.get("owner_title")) or "", now_min=gm): edge -= 1.5
        except Exception: pass
    if hdet.get("blessed"):
        edge += BLESSED_PTS
    if is_defender:
        edge += DEFENDER_GROUND   # every current CB's goal is defender land
        if b_loc:
            hm, hr = _county_terrain(conn, b_loc)
            edge += (1.0 if hm else 0.0) + (0.5 if hr else 0.0)
        # M8: the relief plea that reached the liege — his weight leans
        # into every defending field for the rest of the war.
        if facts and facts.get("relief_defender"):
            edge += RELIEF_EDGE
    elif b_loc and (b_cid := _county_of(conn, b_loc)) and _siege_temp_c(conn, b_cid, _clock_date_min(conn, day_ord, now_min)[0].toordinal()) <= 2.0:
        edge -= 0.75
    if facts and facts.get("side") == host.get("side"):
        edge += ORATION_PTS.get(facts.get("oration") or "", 0.0)
        edge += STATION_PTS.get(facts.get("station") or "", 0.0)
        if facts.get("present"):
            edge += PRESENT_PTS
        dest_v = facts.get("destrier")
        if isinstance(dest_v, dict):
            dest_v = dest_v.get("bonus")
        if dest_v:
            edge += max(0.0, min(0.5, float(dest_v)))
    return edge


def _host_morale(conn, war, host, side, *, fin_state=None):
    """Morale & supply shock points for `host` (weighting leader + ally arrears/broke flags + hunger)."""
    if not host: return 0.0
    hw = int(host.get("hungry_weeks") or 0)
    if hw <= 0 and conn is not None and host.get("id"):
        try: from db import econ as _econ; hw = int((((_econ.load(conn) or {}).get("hosts") or {}).get(host["id"]) or {}).get("hungry_weeks") or 0)
        except Exception: hw = 0
    hunger_pen = -min(4.5, 1.5 * max(0, hw))
    p_lead = unpaid_morale_penalty(conn, host.get("owner_title"), fin_state=fin_state)
    akeys = _det(host.get("detail")).get("ally_keys") or {}
    if not akeys: return p_lead + hunger_pen
    raw_c = host.get("contributions")
    con = dict(raw_c) if isinstance(raw_c, dict) else _det(raw_c)
    total = sum(int(v or 0) for v in con.values() if int(v or 0) > 0)
    if total <= 0: return p_lead + hunger_pen
    broke_al = (set((_det((war or {}).get("detail")).get("broke_allies") or {}).get(side) or ())
                | set(((war or {}).get("_broke_allies") or {}).get(side) or ()))
    ally_pen, ally_c = 0.0, 0
    for a_top, ts in sorted(akeys.items()):
        c_a = sum(int(con.get(t) or 0) for t in (ts or ()) if int(con.get(t) or 0) > 0)
        if c_a <= 0: continue
        pa = min(unpaid_morale_penalty(conn, a_top, fin_state=fin_state), float(UNPAID_MORALE_PENALTY[1]) if a_top in broke_al else 0.0)
        ally_pen += (c_a / float(total)) * pa; ally_c += c_a
    return max(0.0, (total - ally_c) / float(total)) * p_lead + ally_pen + hunger_pen


def resolve_battle(conn, war, ha, hd, day_ord):
    """Edges from the ledger, phases from battle_math — the one resolution
    path. Returns the battle report; commits nothing."""
    det = _det(war["detail"])
    facts = _player_facts(det, day_ord, conn=conn, war=war)
    # M8: the relief plea that got through — once the liege KNOWS, his
    # weight leans into every defending field (a recorded fact, war-long).
    rel = (det.get("leaguer_prep") or {}).get("relief") or {}
    if rel.get("day") is not None and not rel.get("taken"):
        facts["relief_defender"] = True
    # Realm Statecraft 1.4: a relieving host that has come up to the besieged
    # walls carries the same weight in the week it arrives (a recorded
    # arrival, never presence).
    if _relief_arrived(war, hd, day_ord):
        facts["relief_defender"] = True
    b_loc = hd.get("loc_id") or ha.get("loc_id") or _county_fort(conn, war.get("goal_title")) or ""
    edge_a = _host_edge(conn, ha, False, facts, _is_raid(war), battle_loc=b_loc, day_ord=day_ord)
    edge_d = _host_edge(conn, hd, True, facts, _is_raid(war), battle_loc=b_loc, day_ord=day_ord)
    str_a = host_banners(conn, ha)
    str_d = host_banners(conn, hd)
    fst = None
    try:
        from db import finance_engine as _fe
        fst = _fe._load_state(conn) if conn else {}
        drill_until = fst.get("drill_until") or {} if isinstance(fst, dict) else {}
        top_a = ha.get("owner_title") or war.get("attacker_title")
        top_d = hd.get("owner_title") or war.get("defender_title")
        if top_a in drill_until and int(drill_until[top_a] or 0) >= int(day_ord):
            str_a *= 1.05
        if top_d in drill_until and int(drill_until[top_d] or 0) >= int(day_ord):
            str_d *= 1.05
    except Exception as exc:
        print(f"[war] battle drill bonus skipped: {exc}")
    morale_a = _host_morale(conn, war, ha, "attacker", fin_state=fst)
    morale_d = _host_morale(conn, war, hd, "defender", fin_state=fst)
    rep = battle_math(war["id"], day_ord, str_a, str_d, edge_a, edge_d,
                      morale_delta=morale_a - morale_d)
    rep["day"] = day_ord
    rep["edge_a"], rep["edge_d"] = round(edge_a, 3), round(edge_d, 3)
    rep["morale_a"], rep["morale_d"] = round(morale_a, 3), round(morale_d, 3)
    rep["cmd_a"] = _battle_commander(conn, ha, day_ord=day_ord)
    rep["cmd_d"] = _battle_commander(conn, hd, day_ord=day_ord)
    return rep


def _phase_clause(rep):
    """One spoken clause from the phase record — never a number."""
    try:
        ph = rep.get("phases") or []
        if len(ph) < 3 or not rep.get("battle"):
            return ""
        w = 1 if int(rep.get("step") or 0) > 0 else -1
        s1 = 1 if ph[0]["m"] * w > 0 else -1
        s3 = 1 if ph[2]["m"] * w > 0 else -1
        if rep.get("rout"):
            return (" — the charge carried all before it" if s1 > 0 else
                    " — the line broke at the second push and the horsemen "
                    "did the rest")
        if s1 < 0:
            return " — the charge broke on their shields, but the press told"
        if s3 < 0:
            return " — the charge told, though the field grew dear by dusk"
        return " — charge, press, and break, the day ran one way"
    except Exception:
        return ""


def _campaign_week(conn, war, day_ord, events, state=None):
    det = _det(war["detail"])
    if int(det.get("last_campaign_day") or 0) >= day_ord:
        return   # crash-replay guard: this week already fought
    hosts = _hosts_of(conn, war["id"])
    ha, hd = hosts.get("attacker"), hosts.get("defender")
    if not ha or not hd or ha["state"] == "disbanded" \
            or hd["state"] == "disbanded":
        return   # the banners are still gathering

    # Priced peace: an AI crown at war with the PLAYER that is losing badly
    # (or whose goal fort has fallen) sends him terms, once a month. Reads and
    # a diplomacy instrument only - the war row is untouched, so the week's
    # own score/detail writes below cannot be clobbered. AI-vs-AI: no-op.
    from db import peace_terms
    peace_terms.maybe_ai_offer(conn, war, day_ord)
    # Realm Statecraft wave 3 (B3): AI-vs-AI priced peace (ruler_ai, behind
    # AI_PRICED_PEACE). A struck peace ends the war: the week stops here, or
    # it would charge bread and write a battle onto an ended war.
    from db import ruler_ai
    if ruler_ai.peace_week(conn, war, day_ord, events):
        return

    # Realm Statecraft 1.4: an AI defender facing a leaguer decides, weekly,
    # whether to march to lift it (Tier A only; keyed dice; writes the host's
    # order, which takes the road from the next march pass).
    try:
        from db import host_orders
        if host_orders.ai_week(conn, war, ha, hd, day_ord):
            hosts = _hosts_of(conn, war["id"])
            ha, hd = hosts.get("attacker"), hosts.get("defender")
    except Exception as exc:
        print(f"[war] host AI skipped: {exc}")

    try:
        from db import finance_engine as _fe_des
        _fst_des = _fe_des._load_state(conn)
        _apply_unpaid_desertion(conn, war, ha, day_ord, fin_state=_fst_des)
        _apply_unpaid_desertion(conn, war, hd, day_ord, fin_state=_fst_des)
        _ctx_fr = WarContext(conn, day_ord)
        _apply_vassal_fracture(conn, war, ha, day_ord, fin_state=_fst_des, ctx=_ctx_fr)
        _apply_vassal_fracture(conn, war, hd, day_ord, fin_state=_fst_des, ctx=_ctx_fr)
    except Exception as exc:
        print(f"[war] unpaid desertion/fracture skipped: {exc}")

    if int(ha["banners"] or 0) <= 0 or int(hd["banners"] or 0) <= 0:
        _end_checks(conn, war, int(war["score"]), int(ha["banners"] or 0),
                    int(hd["banners"] or 0), (False, False), day_ord, events)
        return

    in_enemy_a = in_enemy_d = False
    try:
        from db import econ as _econ, econ_war as ew
        folk = (_econ.load(conn) or {}).get("counties") or {}
        if folk:
            liege_map, _holders = ew._political_maps(conn)
            in_enemy_a = _bread_county(conn, war, ha, day_ord, liege_map) == ""
            in_enemy_d = _bread_county(conn, war, hd, day_ord, liege_map) == ""
    except Exception as exc:
        print(f"[war] foraging upkeep check skipped: {exc}")
    charge_a, broke_a = _side_upkeep(
        conn, war, ha, "attacker", day_ord=day_ord,
        upkeep_mult=ENEMY_TERRITORY_UPKEEP_MULT if in_enemy_a else 1.0)
    charge_d, broke_d = _side_upkeep(
        conn, war, hd, "defender", day_ord=day_ord,
        upkeep_mult=ENEMY_TERRITORY_UPKEEP_MULT if in_enemy_d else 1.0)
    ba = war.get("_broke_allies") or {}
    if any(ba.get(s) for s in ("attacker", "defender")):
        det["broke_allies"] = {"attacker": list(ba.get("attacker") or []), "defender": list(ba.get("defender") or [])}
        war = dict(war, detail=json.dumps(det))
    elif det.pop("broke_allies", None) is not None:
        war = dict(war, detail=json.dumps(det))

    bp = det.get("battle_pending") or {}
    if int(bp.get("day") or -1) == day_ord:
        # M6: the field is ARMED — the player stands at the front and the
        # battle waits for the dawn scene. resolve_armed_battle lands it
        # (from the vignette's charge, or tomorrow's sweep) with THIS
        # day's keys, so waiting can never change the dice. Charge the
        # week's bread once and record the broke flags as facts;
        # last_campaign_day stays unset so the resolver may land.
        if not bp.get("upkeep_done"):
            bp["broke"] = [bool(broke_a), bool(broke_d)]
            bp["upkeep_done"] = True
            # 1.4: the week's mode, fixed on its own day (a field armed by
            # arm_battle carries it already; a planted fact gets it here).
            if "mode" not in bp:
                bp["mode"] = week_mode(conn, war, ha, hd, day_ord) or ""
            det["battle_pending"] = bp
            bread = _bread_plan(conn, war, ha, hd, charge_a, charge_d, day_ord, enemy_scaled=True)
            conn.execute("BEGIN TRANSACTION")
            try:
                conn.execute("MATCH (w:WarNode {id: $id}) SET w.detail = $d",
                             {"id": war["id"], "d": json.dumps(det)})
                _debit_bread(conn, bread)
                conn.execute("COMMIT")
            except Exception as exc:
                try:
                    conn.execute("ROLLBACK")
                except Exception:
                    pass
                print(f"[war] armed-week upkeep rolled back: {exc}")
            else:
                _credit_bread(conn, bread)       # the bread reaches the county's folk
        return

    # Realm Statecraft 1.4 (Review finding 3): the week ALWAYS costs bread
    # and ages the war; only a week in CONTACT (or a skirmish in the default
    # posture) rolls the field.
    mode = week_mode(conn, war, ha, hd, day_ord)
    if not mode:
        # R1: a week the raiders spend in the county with nobody to meet
        # them is a week's plunder: the countryside is theirs.
        plunder = RAID_PLUNDER_STEP if (_is_raid(war)
                                        and raid_in_county(conn, war, ha)
                                        and not _raid_declines_field(
                                            ha, hd, day_ord)) else 0
        _quiet_week(conn, war, ha, hd, (charge_a, charge_d),
                    (bool(broke_a), bool(broke_d)), day_ord, events,
                    plunder=plunder, enemy_scaled=True)
        return
    rep = week_report(conn, war, ha, hd, day_ord, mode)
    if broke_a:
        rep["step"] -= BROKE_SCORE_PRESSURE   # unpaid hosts desert the fire
    if broke_d:
        rep["step"] += BROKE_SCORE_PRESSURE
    rep["broke"] = [bool(broke_a), bool(broke_d)]
    _commit_battle(conn, war, ha, hd, rep, (charge_a, charge_d),
                   day_ord, events, state=state, enemy_scaled=True)


# ---------------------------------------------------------------------------
# Realm Statecraft 1.4: CONTACT — a ledger predicate. No player position is
# ever read here: hosts' places are their own recorded loc_id, the march's
# recorded route plan, and the siege blob.
# ---------------------------------------------------------------------------

def _county_of(conn, loc_id):
    """The County a place lies in (CONTAINS walked up, one hop a query)."""
    node = loc_id
    for _ in range(8):
        if not node:
            return None
        row = _one(conn, "MATCH (n:LocationNode {id: $n}) RETURN n.type",
                   {"n": node})
        if not row:
            return None
        if row[0] == "County":
            return node
        up = _one(conn, "MATCH (p:LocationNode)-[:CONTAINS]->"
                        "(n:LocationNode {id: $n}) RETURN p.id "
                        "ORDER BY p.id LIMIT 1", {"n": node})
        node = up[0] if up else None
    return None


def _host_home(conn, host):
    return _county_fort(conn, host["owner_title"])


def _host_place(conn, host):
    """Where a host off the road stands: its loc_id, else its own seat (an
    attacker before its first march, a legacy defender)."""
    return host.get("loc_id") or _host_home(conn, host)


def _plan_county(det_h, day_ord):
    """The county a marching host is in on day_ord by its recorded route
    plan ([[day, county], ...], written when the march began), or None."""
    plan = det_h.get("route") or []
    here = None
    for d, county in plan:
        if int(d) <= day_ord:
            here = county
        else:
            break
    return here


def host_county_on(conn, host, day_ord):
    """The ledger's county for a host on a day: the route plan while it
    marches (None when the march has no plan — a headless ledger march is
    nowhere in particular), else the county of where it stands."""
    if not host or host.get("state") == "disbanded":
        return None
    if host.get("state") == "marching":
        return _plan_county(_det(host.get("detail")), day_ord)
    return _county_of(conn, _host_place(conn, host))


def host_battleground(conn, war, *, is_siege=False):
    """Deterministic open-ground POI or besieged settlement battleground for `war`."""
    try:
        from db import war_field as _wf
        return _wf.select_battleground(conn, war, is_siege=is_siege)
    except Exception:
        return None


def _relief_arrived(war, hd, day_ord=None):
    """A relieving defender stands at the besieged fort (recorded fact).
    With day_ord: only in the week of its arrival — the relief's own field,
    the one that carries RELIEF_EDGE (every week after is the leaguer's
    ordinary contact; measured: a war-long edge moved the decade's pacing)."""
    if not hd or hd.get("state") == "disbanded":
        return False
    rel = _det(hd.get("detail")).get("relief_arrived") or {}
    if day_ord is not None and \
            not 0 <= int(day_ord) - int(rel.get("day") or 0) < EVAL_PERIOD_DAYS:
        return False
    sg = _det(war.get("detail")).get("siege") or {}
    return bool(rel.get("loc") and sg.get("invest_day")
                and not sg.get("fallen_day")
                and rel.get("loc") == (sg.get("target_loc") or rel.get("loc"))
                and hd.get("loc_id") == rel.get("loc"))


def in_contact(conn, war, ha, hd, day_ord):
    """Tier B (AI-vs-AI, positionless): the attacker has invested, exactly as
    it always sat down. Tier A: the attacker sits before its target, or the
    two hosts share a county on this day (arrived in the defender's county,
    a relief come up to the walls, a march passing through)."""
    if not ha or not hd:
        return False
    if _is_raid(war):
        # R1: the raiders are in the county (their ride landed and they have
        # not turned for home): whoever rides against them finds them.
        return raid_in_county(conn, war, ha)
    sg = _det(war.get("detail")).get("siege") or {}
    invested = bool(sg.get("invest_day")) and int(sg["invest_day"]) <= day_ord
    if war.get("tier") != "A":
        return invested
    if invested and ha.get("state") != "marching" and (
            not sg.get("target_loc") or ha.get("loc_id") == sg["target_loc"]):
        return True
    ca = host_county_on(conn, ha, day_ord)
    return bool(ca) and ca == host_county_on(conn, hd, day_ord)


def _default_posture(war, oa, od):
    """The attacker advancing on the prize, both sides seeking battle (an
    advance order always names its target's title; none = the goal)."""
    return (oa.get("kind") == "advance" and oa.get("stance") == "seek"
            and (oa.get("target_title") or war["goal_title"])
            == war["goal_title"]
            and od.get("stance") == "seek"
            and od.get("kind") in ("hold", "relieve"))


def _raid_declines_field(ha, hd, day_ord):
    """Final review F2: a raiding party at stance 'avoid' while the
    defender's host stands ready to meet it (not itself avoiding) is
    slipping past, not plundering the countryside at leisure."""
    from db import host_orders
    if not ha or not hd:
        return False
    oa = host_orders.effective_order(ha, day_ord)
    od = host_orders.effective_order(hd, day_ord)
    return oa.get("stance") == "avoid" and od.get("stance") != "avoid"


def week_mode(conn, war, ha, hd, day_ord):
    """'battle' | 'skirmish' | None — does this campaign week roll a field?
    The one predicate the inline week, the armed field and the front's peek
    all share, so engagement can never change the dice."""
    from db import host_orders
    oa = host_orders.effective_order(ha, day_ord)
    od = host_orders.effective_order(hd, day_ord)
    if in_contact(conn, war, ha, hd, day_ord):
        if od.get("stance") == "avoid":
            return None            # the defender keeps behind his walls
        if oa.get("stance") == "avoid":
            sg = _det(war.get("detail")).get("siege") or {}
            pinned = bool(sg.get("invest_day")) and not sg.get("fallen_day") \
                and ha.get("state") == "besieging"
            if not (pinned and _relief_arrived(war, hd)):
                return None        # it declines the field unless caught
        return "battle"
    if _is_raid(war):
        return None    # F2: a raid not yet in contact fights no skirmish on the road
    if _default_posture(war, oa, od):
        return "skirmish"
    return None


def week_report(conn, war, ha, hd, day_ord, mode):
    """The week's battle report for a mode (a skirmish scales the step)."""
    rep = resolve_battle(conn, war, ha, hd, day_ord)
    if mode == "skirmish":
        rep["skirmish"] = True
        rep["step"] = int(round(rep["step"] * SKIRMISH_STEP_MULT))
        if SKIRMISH_STEP_MULT < 1.0:
            rep["rout"] = False      # a meeting on the road, not a pursuit
    return rep


def _quiet_week(conn, war, ha, hd, charges, broke, day_ord, events, plunder=0, enemy_scaled=False):
    """A week with no field: the bread is still eaten, an unpaid host still
    bleeds score, the war still ages toward its fatigue. Single-statement
    writes, guard first (a crash between costs a week's bread, never two).
    `plunder` (R1): a raid's uncontested week in the raided county."""
    det = _det(war["detail"])
    det["last_campaign_day"] = day_ord
    charge_a, charge_d = charges
    broke_a, broke_d = broke
    score = int(war["score"]) + int(plunder or 0)
    if broke_a:
        score -= BROKE_SCORE_PRESSURE
    if broke_d:
        score += BROKE_SCORE_PRESSURE
    score = max(-SCORE_CAP, min(SCORE_CAP, score))
    bread = _bread_plan(conn, war, ha, hd, charge_a, charge_d, day_ord, enemy_scaled=enemy_scaled)
    try:
        conn.execute("MATCH (w:WarNode {id: $id}) SET w.score = $s, "
                     "w.detail = $det",
                     {"id": war["id"], "s": score, "det": json.dumps(det)})
        _debit_bread(conn, bread)
    except Exception as exc:
        print(f"[war] quiet week for {war['id']} skipped: {exc}")
        return
    _credit_bread(conn, bread)                   # the bread reaches the county's folk
    war = dict(war, score=score, detail=json.dumps(det))
    _end_checks(conn, war, score, int(ha["banners"]), int(hd["banners"]),
                (broke_a, broke_d), day_ord, events)


def _end_checks(conn, war, score, na, nd, broke, day_ord, events):
    """The weekly end rules — a host wiped out, capitulation, the fatigue
    white peace — shared by the fought week and the quiet one."""
    age = day_ord - int(war["started_day"])
    broke_a, broke_d = (list(broke) + [False, False])[:2]
    fatigue = BROKE_FATIGUE_DAYS if (broke_a or broke_d) else WAR_FATIGUE_DAYS
    if na <= 0 and nd <= 0:
        _make_peace(conn, war, "white", day_ord, events)
    elif na <= 0:
        _make_peace(conn, war, "defender", day_ord, events)
    elif nd <= 0:
        _make_peace(conn, war, "attacker", day_ord, events)
    elif score >= SCORE_CAPITULATE:
        _make_peace(conn, war, "attacker", day_ord, events)
    elif score <= -SCORE_CAPITULATE:
        _make_peace(conn, war, "defender", day_ord, events)
    elif _is_raid(war) and day_ord >= raid_end_day(war):
        # R1: the raiders turn for home after their weeks; who had the better
        # of it is the score (the raiders' loot rides only with a win).
        _make_peace(conn, war, "attacker" if score > 0 else
                    ("defender" if score < 0 else "white"), day_ord, events)
    elif age > fatigue and abs(score) < FATIGUE_WHITE_MAX_SCORE:
        _make_peace(conn, war, "white", day_ord, events)


def resolve_armed_battle(conn, war, events, state=None):
    """An ARMED week resolves — from the vignette's charge (live) or the
    next daily pass's sweep (unengaged). Same day keys as the inline path;
    the bread was already charged on the armed day. Gated entirely on the
    WRITTEN battle_pending fact, so player-absent replays never come here.
    Returns the report, or None if there was nothing left to land."""
    det = _det(war["detail"])
    bp = det.get("battle_pending") or {}
    day_ord = int(bp.get("day") or 0)
    if not day_ord or war.get("status") != "raging":
        return None
    if int(det.get("last_campaign_day") or 0) >= day_ord:
        return None   # already landed (crash replay)
    hosts = _hosts_of(conn, war["id"])
    ha, hd = hosts.get("attacker"), hosts.get("defender")
    if not ha or not hd or ha["state"] == "disbanded" \
            or hd["state"] == "disbanded":
        det.pop("battle_pending", None)   # the war moved on under him
        conn.execute("MATCH (w:WarNode {id: $id}) SET w.detail = $d",
                     {"id": war["id"], "d": json.dumps(det)})
        return None
    if int(ha["banners"] or 0) <= 0 or int(hd["banners"] or 0) <= 0:
        _end_checks(conn, war, int(war["score"]), int(ha["banners"] or 0),
                    int(hd["banners"] or 0), (False, False), day_ord, events)
        return None
    # The mode was decided on the armed day (week_mode, that day's facts): a
    # later order or march can never turn an armed skirmish into a field.
    mode = bp.get("mode")
    if mode is None:
        mode = week_mode(conn, war, ha, hd, day_ord) or ""
    broke = list(bp.get("broke") or [False, False]) + [False, False]
    if not mode:
        # No contact that day: the week lands quiet (bread once, as armed).
        det.pop("battle_pending", None)
        charges = (0, 0) if bp.get("upkeep_done") else (
            _side_upkeep(conn, war, ha, "attacker")[0],
            _side_upkeep(conn, war, hd, "defender")[0])
        _quiet_week(conn, dict(war, detail=json.dumps(det)), ha, hd, charges,
                    (bool(broke[0]), bool(broke[1])), day_ord, events)
        return None
    rep = week_report(conn, war, ha, hd, day_ord, mode)
    if broke[0]:
        rep["step"] -= BROKE_SCORE_PRESSURE
    if broke[1]:
        rep["step"] += BROKE_SCORE_PRESSURE
    rep["broke"] = [bool(broke[0]), bool(broke[1])]
    if bp.get("upkeep_done"):
        charges = (0, 0)
    else:   # armed but the campaign pass never ran (crash window) — quote now
        charges = (_side_upkeep(conn, war, ha, "attacker")[0],
                   _side_upkeep(conn, war, hd, "defender")[0])
    _commit_battle(conn, war, ha, hd, rep, charges, day_ord, events, state=state)
    return rep


def _commit_battle(conn, war, ha, hd, rep, charges, day_ord, events, state=None, enemy_scaled=False):
    """Score, gold, banners, the event, the report — one transaction (the
    inline weekly path, the vignette's charge, and the sweep all land
    here); then post-commit fates and the peace tail, exactly as the old
    single-formula week did."""
    det = _det(war["detail"])
    det.pop("battle_pending", None)   # the armed fact is spent when we land
    step = int(rep["step"])
    charge_a, charge_d = charges
    atk, dfd = war["attacker_title"], war["defender_title"]
    score = max(-SCORE_CAP, min(SCORE_CAP, int(war["score"]) + step))

    cas_a = cas_d = 0
    battle = abs(step) >= BATTLE_STEP_MIN
    rep["battle"] = battle
    atk_lost = step < 0
    if battle:
        lb, lp, lc = TIERB_CAS_LOSER
        wb, wp, wc = TIERB_CAS_WINNER
        rout = bool(rep.get("rout"))
        loser_frac = min(lc + (ROUT_CAS_LOSER if rout else 0.0),
                         lb + lp * abs(step)
                         + (ROUT_CAS_LOSER if rout else 0.0))
        winner_frac = min(wc, wb + wp * abs(step))
        if rout:
            winner_frac = max(0.01, winner_frac + ROUT_CAS_WINNER)
        cas_a = int(int(ha["banners"]) * (loser_frac if atk_lost
                                          else winner_frac))
        cas_d = int(int(hd["banners"]) * (winner_frac if atk_lost
                                          else loser_frac))
        # Per-phase apportionment — REPORT ONLY (passage narration and the
        # news clause read it; the ledger writes only the totals).
        wts = [1.0 + abs(p["m"]) for p in rep["phases"]]
        lwts = list(wts)
        if rout:
            lwts[2] *= 2.0   # the pursuit is where fields turn cruel
        tot, ltot = (sum(wts) or 1.0), (sum(lwts) or 1.0)
        for i, p in enumerate(rep["phases"]):
            la = (lwts[i] / ltot) if atk_lost else (wts[i] / tot)
            ld = (wts[i] / tot) if atk_lost else (lwts[i] / ltot)
            p["cas_a"], p["cas_d"] = int(cas_a * la), int(cas_d * ld)
    rep["cas_a"], rep["cas_d"] = cas_a, cas_d

    det["last_campaign_day"] = day_ord
    det["battle"] = rep   # replaced weekly; the vignette's source of truth
    # M7: a TRUE defender field win while the leaguer holds is the relief
    # reaching the walls — recorded works undone, read by the derivation.
    sg = det.get("siege") or {}
    if battle and atk_lost and sg.get("invest_day") \
            and not sg.get("fallen_day"):
        sg["setback"] = int(sg.get("setback") or 0) \
            + SIEGE_RELIEF_SETBACK_MULT * abs(step)
        det["siege"] = sg

    bread = _bread_plan(conn, war, ha, hd, charge_a, charge_d, day_ord, enemy_scaled=enemy_scaled)
    conn.execute("BEGIN TRANSACTION")
    try:
        conn.execute("MATCH (w:WarNode {id: $id}) SET w.score = $s, "
                     "w.detail = $det",
                     {"id": war["id"], "s": score, "det": json.dumps(det)})
        _debit_bread(conn, bread)
        if cas_a:
            conn.execute("MATCH (h:HostNode {id: $id}) "
                         "SET h.banners = h.banners - $c",
                         {"id": ha["id"], "c": cas_a})
        if cas_d:
            conn.execute("MATCH (h:HostNode {id: $id}) "
                         "SET h.banners = h.banners - $c",
                         {"id": hd["id"], "c": cas_d})
        conn.execute("COMMIT")
    except Exception as exc:
        try:
            conn.execute("ROLLBACK")
        except Exception:
            pass
        print(f"[war] campaign week for {war['id']} rolled back: {exc}")
        return
    if battle:
        winner_name = (det.get("atk_name") if step > 0
                       else det.get("def_name"))
        _mint_event(conn, war, "war_battle", day_ord,
                    f"They speak of a hard field near "
                    f"{_strip(det.get('goal_name', 'the border'))}: "
                    f"{winner_name} had the better of it"
                    f"{_phase_clause(rep)}.")
    _credit_bread(conn, bread)       # the bread reaches the county's folk (before any econ reader below)

    if battle:
        # Named fates (M3) — post-commit by design: kill/request_death run
        # their own transactions and must never nest inside the campaign's.
        # The report is enriched with the fate record and re-persisted (one
        # SET) so the vignette and the homecoming read the same truth.
        try:
            _battle_fates(conn, war, ha, hd, step, day_ord, events, rep=rep,
                          state=state)
            det["battle"] = rep
            conn.execute("MATCH (w:WarNode {id: $id}) SET w.detail = $d",
                         {"id": war["id"], "d": json.dumps(det)})
        except Exception as exc:
            print(f"[war] battle fates skipped: {exc}")
        # Military options: the hired companies take their share of the
        # field's dead (post-commit; the finance book is its own store).
        try:
            from db import finance_engine as _fe, finance_military as _fm
            fst = _fe._load_state(conn)
            touched = False
            # THE WORD W8c: only HIS companies' losses are his news (a
            # stranger's sellswords breaking far off reach him by word, if
            # at all) - the books are written for every host either way.
            _pid_c, _mine_c = _player_and_titles(conn)
            _mine_c = set(_mine_c or ())
            for host, cas in ((ha, cas_a), (hd, cas_d)):
                b = int(host["banners"])
                if cas > 0 and b > 0 and not _is_raid(war) \
                        and _fm.company_men(fst, host["owner_title"]):
                    for line in _fm.apply_company_losses(
                            fst, host["owner_title"], cas / b,
                            conn=conn, day_ord=day_ord) or []:
                        if host["owner_title"] in _mine_c:
                            # The captain's word (no toast, 2026-10-27).
                            try:
                                from db import word as _word
                                seat = _word.seat_of(conn, _pid_c) or ""
                                _word.send_word(
                                    conn, facts=[f"Of your hired company: {line}."],
                                    subjects=[], origin_id=seat,
                                    scope="auto", kind="company_losses",
                                    bearer=_word.steward_of(conn, seat))
                            except Exception as exc:
                                print(f"[war] word of company losses skipped: {exc}")
                    touched = True
            if touched:
                _fe._save_state(conn, fst)
        except Exception as exc:
            print(f"[war] company losses skipped: {exc}")
        try:
            _pid, _ptitles = _player_and_titles(conn)
            p_set = set(_ptitles or [])
            phost = None
            if p_set:
                for _h in (ha, hd):
                    try:
                        _con = json.loads(_h.get("contributions") or "{}")
                    except Exception:
                        _con = {}
                    if _h.get("owner_title") in p_set or any(
                            t in p_set and int(_con.get(t, 0)) > 0
                            for t in _con):
                        phost = _h
                        break
                if phost is None:
                    _summ = det.get("summons") or {}
                    if _summ.get("answer") in ("answer_call", "send_banners"):
                        if _summ.get("side") == "attacker":
                            phost = ha
                        elif _summ.get("side") == "defender":
                            phost = hd
                if phost is None and _pid:
                    for _h in (ha, hd):
                        if _h.get("commander_cid") == _pid:
                            phost = _h
                            break
            if phost is not None:
                p_side = phost.get("side") or ("attacker" if phost.get("id") == ha.get("id") else ("defender" if phost.get("id") == hd.get("id") else ""))
                rep_winner = rep.get("winner") or ("attacker" if step > 0 else ("defender" if step < 0 else ""))
                _pres_day = int((det.get("present") or {}).get("day") or -1)
                p_fought = (
                    (phost.get("commander_cid") == _pid)
                    or bool(_player_facts(det, day_ord, conn=conn, war=war).get("present"))
                    or (_pres_day == day_ord)
                )
                if p_fought:
                    _hrow = _one(conn, "MATCH (h:HostNode {id: $id}) "
                                       "RETURN h.knights, h.levy ORDER BY h.id LIMIT 1",
                                 {"id": phost["id"]})
                    _kn_before = json.loads(phost.get("knights") or "[]")
                    _kn_raw = _hrow[0] if _hrow else phost.get("knights")
                    _lv_raw = _hrow[1] if _hrow else phost.get("levy")
                    _kn_cids = json.loads(_kn_raw or "[]")
                    _lv_cids = json.loads(_lv_raw or "[]")
                    # Knights II K8: the lord was present at the battle -> he saw
                    # his knights fight and learns their martial via 'saw'.
                    if _pid:
                        try:
                            from db import knights as _kn_mod, skills as _skills
                            _p_top = _kn_mod.top_title_of(conn, _pid)
                            _p_ros_cids = {
                                k["cid"]
                                for k in (_kn_mod.roster(conn, _p_top) if _p_top else [])
                                if k.get("cid")
                            }
                            _own_host = bool(phost.get("owner_title") in p_set)
                            _at_min = int(day_ord) * 1440 + 720
                            for _kcid in dict.fromkeys(list(_kn_before) + list(_kn_cids)):
                                if _kcid and _kcid != _pid and (_own_host or _kcid in _p_ros_cids):
                                    _skills.learn_skill(conn, _pid, _kcid, "martial", "saw", _at_min)
                        except Exception as _exc:
                            print(f"[war] post-battle learn_skill skipped: {_exc}")
                    if rep_winner and p_side and rep_winner == p_side:
                        from db import knights_make as _km
                        rode_cids = list(dict.fromkeys(
                            list(_kn_cids) + list(_lv_cids)))
                        try:
                            from db import knights as _kn_mod
                            for _mcid in list(_kn_cids) + ([_pid] if _pid else []):
                                _sq = _kn_mod.squire_of(conn, _mcid)
                                _sq_cid = _sq.get("cid") if isinstance(_sq, dict) else _sq
                                if _sq_cid and _sq_cid not in rode_cids:
                                    rode_cids.append(_sq_cid)
                        except Exception:
                            pass
                        _km.on_player_battle(conn, war["id"], rode_cids, day_ord)
        except Exception as exc:
            print(f"[war] on_player_battle skipped: {exc}")

    war = dict(war, score=score, detail=json.dumps(det))
    na, nd = int(ha["banners"]) - cas_a, int(hd["banners"]) - cas_d
    _end_checks(conn, war, score, na, nd,
                (rep.get("broke") or [False, False]), day_ord, events)


# ---------------------------------------------------------------------------
# M4-lite: the march. Hosts appear on the overworld as journeys written
# straight into GameState.journeys (the tick advances them); headless runs
# fall back to a keyed ledger ETA. The defender keeps his ground in v1.
# ---------------------------------------------------------------------------

def _journeys_blob(conn):
    row = _one(conn, "MATCH (g:GameState) RETURN coalesce(g.journeys, '')")
    try:
        return json.loads(row[0]) if row and row[0] else []
    except Exception:
        return []


def _save_journeys_blob(conn, journeys):
    conn.execute("MATCH (g:GameState) SET g.journeys = $j",
                 {"j": json.dumps(journeys)})


def _county_fort(conn, title_id):
    cap = _one(conn, "MATCH (t:TitleNode {id: $t})-[:CAPITAL_LOCATION]->"
                     "(l:LocationNode) RETURN l.id, l.type", {"t": title_id})
    if not cap:
        return None
    loc = cap[0]
    row = _one(conn, "MATCH (c:LocationNode {id: $c})-[:CONTAINS]->"
                     "(f:LocationNode) WHERE f.type = 'Fortification' "
                     "RETURN f.id ORDER BY f.id LIMIT 1", {"c": loc})
    if row:
        return row[0]
    # A duke's or king's capital is a Duchy/Kingdom polygon, which holds no
    # fortification directly (CONTAINS nests two levels): the seat is his
    # SEAT COUNTY's fort (manpower.realm_seat_county, the household-seat
    # rule), never the map polygon -- no road, cell or anchor can be built
    # on a polygon.
    if cap[1] != "County":
        from db import manpower
        seat = manpower.realm_seat_county(conn, title_id)
        if seat:
            fort = _fort_in_county(conn, seat)
            if fort:
                return fort
    return loc


def _war_now(conn, war_id):
    """The war row as it stands now (a pass may have rewritten its detail)."""
    return next((w for w in active_wars(conn) if w["id"] == war_id), None)


def _fort_in_county(conn, county_id):
    if not county_id:
        return None
    row = _one(conn, "MATCH (c:LocationNode {id: $c})-[:CONTAINS]->"
                     "(f:LocationNode) WHERE f.type = 'Fortification' "
                     "RETURN f.id ORDER BY f.id LIMIT 1", {"c": county_id})
    return row[0] if row else county_id


def order_dest(conn, war, host, order):
    """Where a host's order sends it, or None (stay where it stands).
    advance: its named fort, else the goal's (attacker only); withdraw: its
    own seat; relieve: the besieged fort while a leaguer stands (defender
    only); hold: nowhere."""
    kind = (order or {}).get("kind")
    if kind == "advance" and host["side"] == "attacker":
        # An invested siege pins the goal; a king's death must not lift the leaguer.
        if not order.get("target_loc"):
            sg = _det(war.get("detail")).get("siege") or {}
            if sg.get("invest_day") and not sg.get("fallen_day"):
                return sg.get("target_loc") or _county_fort(conn, war["goal_title"])
        return order.get("target_loc") or _county_fort(conn, war["goal_title"])
    if kind == "withdraw":
        return _host_home(conn, host)
    if kind == "relieve" and host["side"] == "defender":
        sg = _det(war.get("detail")).get("siege") or {}
        if sg.get("invest_day") and not sg.get("fallen_day"):
            return sg.get("target_loc") or _county_fort(conn, war["goal_title"])
    return None


def _route_plan(conn, row, start_day, dst):
    """[[day, county], ...] along a march's road: where the ledger says the
    host is on each day (the contact predicate's pass-through test). Built
    once, from the itinerary's day legs, when the march begins."""
    try:
        from db import rider_fog
        legs = row.get("itinerary") or []
        path = row.get("path") or []
        days = max(1.0, float(row.get("minutes_total") or 0) / 480.0)
        n = max(1, len(legs))
        plan = []
        for i, leg in enumerate(legs):
            pt = rider_fog.path_ahead(path, float(leg.get("f0") or 0.0))
            if not pt:
                continue
            c = rider_fog.county_at(conn, pt[0][0], pt[0][1])
            d = start_day + int(i * days / n)
            if c and (not plan or plan[-1][1] != c):
                plan.append([d, c])
        end = _county_of(conn, dst)
        if end and (not plan or plan[-1][1] != end):
            plan.append([start_day + int(math.ceil(days)), end])
        return plan
    except Exception as exc:
        print(f"[war] route plan skipped: {exc}")
        return []


def _drop_journey(conn, host):
    jid = f"war_host_{host['id']}"
    journeys = _journeys_blob(conn)
    kept = [j for j in journeys if j.get("char_id") != jid]
    if len(kept) != len(journeys):
        _save_journeys_blob(conn, kept)


def _host_label(war, host):
    det_w = _det(war["detail"])
    name = det_w.get("atk_name") if host["side"] == "attacker" \
        else det_w.get("def_name")
    label = _strip(name or host["owner_title"])
    # Realm Statecraft 3.2: the banners of an ally ride under the leader's -
    # "the banners of X and Y" (the names pinned when each joined).
    names = det_w.get("ally_names") or {}
    extra = [_strip(names.get(a) or a) for a in war_allies(war, host["side"])]
    extra = [n for n in extra if n and n != label]
    if extra:
        label += (" and " + extra[0] if len(extra) == 1 else
                  ", " + ", ".join(extra[:-1]) + " and " + extra[-1])
    return label


def _start_march(conn, war, host, det_h, src, dst, day_ord):
    """Saddle up: a real route when the engine is bound, the ledger ETA when
    not. One SET on the host; the journey row rides GameState.journeys."""
    trip_id = f"trip_{host['id']}"
    row = None
    try:
        from db import noble_travel as nt
        if getattr(nt, "_engine", None) is not None and src and dst:
            row = nt._build_trip(
                f"war_host_{host['id']}",
                f"The banners of {_host_label(war, host)}",
                2, src, dst, "npc_war_host", trip_id,
                {"companions": [], "guards": []}, {})
    except Exception:
        row = None
    for k in ("march_done", "relief_arrived", "route", "march_eta"):
        det_h.pop(k, None)
    det_h["march_from"] = src or ""
    det_h["march_start"] = day_ord
    if row:
        # Stables at the seat (military options) quicken the march.
        march_mult = float(_county_adders(
            conn, host["owner_title"]).get("march_mult") or 1.0) or 1.0
        row["minutes_total"] = int(row["minutes_total"]
                                   * ARMY_SPEED_FACTOR / march_mult)
        journeys = _journeys_blob(conn)
        journeys = [j for j in journeys if j.get("char_id") != row["char_id"]]
        journeys.append(row)
        _save_journeys_blob(conn, journeys)
        det_h["route"] = _route_plan(conn, row, day_ord, dst)
    else:
        det_h["march_eta"] = day_ord + MARCH_FALLBACK_DAYS
    conn.execute("MATCH (h:HostNode {id: $id}) SET h.state = 'marching', "
                 "h.journey_trip = $tr, h.target_loc = $tl, h.detail = $d",
                 {"id": host["id"], "tr": trip_id if row else "",
                  "tl": dst or "", "d": json.dumps(det_h)})


def _halt_place(conn, host, det_h, day_ord):
    """Where a marching host stops when its order changes on the road: the
    county its route plan has reached (its fort), else — a headless ledger
    march, which is nowhere in particular — the place it set out from."""
    county = _plan_county(det_h, day_ord)
    if county:
        return _fort_in_county(conn, county)
    return det_h.get("march_from") or _host_home(conn, host)


def _clear_siege_cache():
    try:
        from db import war_leaguer as _wl
        _wl.clear_besieged_cache()
    except Exception:
        pass


def _lift_siege(conn, war, day_ord):
    """The besieger marches away: the leaguer is lifted. invest_day, the works
    and the setback go with it, so siege_progress_at can never fall a fort to
    an absent army. A fallen fort stays fallen (the occupation is the war's)."""
    det = _det(war["detail"])
    sg = det.get("siege") or {}
    if not sg.get("invest_day") or sg.get("fallen_day"):
        return False
    det["siege"] = {}
    det["siege_lifted"] = {"day": day_ord, "loc": sg.get("target_loc", ""),
                           "title": sg.get("target_title", "")}
    det.pop("assault_pending", None)
    # P11 (D15): lifting the castle siege frees the town below it
    freed = sg.get("town_loc") or ""
    if freed and freed in (det.get("occupied_settlements") or {}):
        det["occupied_settlements"].pop(freed, None)
    else:
        freed = ""
    conn.execute("MATCH (w:WarNode {id: $id}) SET w.detail = $d",
                 {"id": war["id"], "d": json.dumps(det)})
    conn.execute("MATCH (h:HostNode {war_id: $w}) WHERE h.state = 'besieging' "
                 "SET h.state = 'camped'", {"w": war["id"]})
    where = _strip(sg.get("target_name") or det.get("goal_name", "the prize"))
    _mint_event(conn, war, "war_siege_lifted", day_ord,
                f"The host of {_strip(det.get('atk_name', ''))} has struck "
                f"its camp before {where}; the leaguer is lifted.")
    _draw_siege_barn(conn, war["id"], sg,
                     sg.get("target_title") or war.get("goal_title"), day_ord)
    try:
        from db import econ_war as _ew
        _ew.sync_siege_lines(conn)
    except Exception as exc:
        print(f"[war] siege_cut lift sync skipped: {exc}")
    _clear_siege_cache()
    if freed:
        try:
            from db import raid_burn
            raid_burn.release_bailey(conn, freed, day_ord, only_war=war["id"])
        except Exception as exc:
            print(f"[war] bailey of {freed} not released: {exc}")
    return True


def _arrival_line(conn, war, host, loc, order):
    det_w = _det(war["detail"])
    name = _host_label(war, host)
    if order.get("kind") == "withdraw":
        return "war_home", f"The host of {name} has come home and camps beneath its own walls."
    if order.get("kind") == "relieve":
        return "war_relief", (f"The host of {name} has come up to relieve "
                              f"{_strip(det_w.get('goal_name', 'the walls'))}.")
    if host["side"] == "attacker" and (order.get("target_title") or
                                       war["goal_title"]) == war["goal_title"]:
        return "war_arrival", (f"The host of {_strip(det_w.get('atk_name', ''))} "
                               f"stands before "
                               f"{_strip(det_w.get('goal_name', 'the prize'))}.")
    row = _one(conn, "MATCH (l:LocationNode {id: $l}) RETURN l.name", {"l": loc})
    there = _strip(row[0]) if row and row[0] else "the enemy's walls"
    return "war_arrival_" + host["side"], f"The host of {name} stands before {there}."


def _march_host(conn, war, host, order, day_ord, events):
    det_h = _det(host["detail"])
    dest = order_dest(conn, war, host, order)

    if host["state"] == "marching":
        if host.get("target_loc") and dest == host["target_loc"]:
            # On the road to where the order sends it: attrition, arrival.
            if int(det_h.get("last_attrition_day") or 0) < day_ord:
                det_h["last_attrition_day"] = day_ord
                # R1: a raiding party of a few score loses no man a day to the
                # road by a floor of one meant for a realm's host.
                m_cid = _county_of(conn, host.get("loc_id") or host.get("target_loc") or "")
                rate = ATTRITION_MARCH + (0.005 if (m_cid and _siege_temp_c(conn, m_cid, day_ord) <= 2.0) else 0.0)
                loss = max(0 if _is_raid(war) else 1,
                           int(int(host["banners"]) * rate))
                loss = min(loss, int(host["banners"]))
                conn.execute("MATCH (h:HostNode {id: $id}) SET h.banners = "
                             "h.banners - $l, h.detail = $d",
                             {"id": host["id"], "l": loss,
                              "d": json.dumps(det_h)})
            arrived = False
            if host["journey_trip"]:
                jid = f"war_host_{host['id']}"
                arrived = all(j.get("char_id") != jid
                              for j in _journeys_blob(conn))
            elif det_h.get("march_eta"):
                arrived = int(det_h["march_eta"]) <= day_ord
            if arrived:
                loc = host["target_loc"] or ""
                det_h["march_done"] = True
                det_h.pop("route", None)
                sg = _det(war["detail"]).get("siege") or {}
                if order.get("kind") == "relieve" and loc and \
                        loc == (sg.get("target_loc") or loc):
                    det_h["relief_arrived"] = {"loc": loc, "day": day_ord}
                conn.execute("MATCH (h:HostNode {id: $id}) SET h.state = "
                             "'camped', h.loc_id = $loc, h.journey_trip = '', "
                             "h.detail = $d",
                             {"id": host["id"], "loc": loc,
                              "d": json.dumps(det_h)})
                kind, line = _arrival_line(conn, war, host, loc, order)
                _mint_event(conn, war, kind, day_ord, line)
            return
        # The order changed on the road: the host halts where it has got to,
        # and sets out again from there if the new order sends it elsewhere.
        here = _halt_place(conn, host, det_h, day_ord)
        _drop_journey(conn, host)
        if dest and dest != here:
            _start_march(conn, war, host, det_h, here, dest, day_ord)
            return
        det_h.pop("route", None)
        det_h.pop("march_eta", None)
        conn.execute("MATCH (h:HostNode {id: $id}) SET h.state = 'camped', "
                     "h.loc_id = $loc, h.journey_trip = '', h.target_loc = '', "
                     "h.detail = $d",
                     {"id": host["id"], "loc": here or "",
                      "d": json.dumps(det_h)})
        return

    # Camped or besieging: march only when the order sends it elsewhere.
    here = _host_place(conn, host)
    if not dest or dest == here:
        return
    if host["side"] == "attacker":
        _lift_siege(conn, war, day_ord)
    _start_march(conn, war, host, det_h, here, dest, day_ord)
    if order.get("kind") == "withdraw":
        _mint_event(conn, war, "war_withdraw_" + host["side"], day_ord,
                    f"The host of {_host_label(war, host)} has turned for home.")


def _march_pass(conn, war, day_ord, events):
    """Tier A: each host follows its effective order (host_orders). The
    defaults reproduce the M4 march exactly: the attacker saddles up on its
    muster day for the goal's fort and sits down when it lands; the defender
    holds its own seat. A journey row is the projection on the map; arrival
    is the row gone (the tick landed it) or the ledger ETA come."""
    from db import host_orders
    for side in ("attacker", "defender"):
        cur = _war_now(conn, war["id"])
        if not cur or cur["status"] != "raging":
            return
        host = _hosts_of(conn, war["id"]).get(side)
        if not host or host["state"] not in ("camped", "marching",
                                             "besieging"):
            continue
        _march_host(conn, cur, host,
                    host_orders.effective_order(host, day_ord),
                    day_ord, events)


# ---------------------------------------------------------------------------
# M7: the siege ledger. One uniform path for both tiers — a Tier-A host
# invests when its real march lands (march_done), a Tier-B host on the
# ledger ETA. The works climb by keyed daily dice, the garrison's keyed
# sorties undo some, recorded setbacks (failed storms teach the attacker,
# relieving fields aid the defender) shift the rest, and the fall comes by
# works or by hunger — whichever the larder loses. Everything derives;
# only events write.
# ---------------------------------------------------------------------------

def siege_supply_days(goal_tier):
    return SIEGE_SUPPLY_BASE + SIEGE_SUPPLY_PER_TIER * \
        de.TIER_ORDER.get(goal_tier or "Count", 1)


def siege_progress_at(war_id, invest_day, day_ord, garrison, setback,
                      pace=1.0, can_sortie=True, wall_level=0, atk_banners=0,
                      *, moat=False, learn_bonus=0.0, intr_bonus=0.0):
    """State of siege works on day_ord — pure, closed-form, paced by wall_level & ratio."""
    if day_ord <= invest_day:
        return 0
    sortie_stag = (zlib.crc32(war_id.encode()) + 3) % 7
    bite = SIEGE_SORTIE_SETBACK + int(garrison) // SIEGE_SORTIE_GARRISON_DIV
    w_mult = 1.0
    if wall_level or atk_banners or moat:
        w_mult = WALL_PACE_MULT.get(max(0, min(3, int(wall_level or 0))), 0.45)
        if moat:
            w_mult = max(0.15, w_mult - 0.12)
        if int(atk_banners or 0) > 0:
            w_mult *= max(0.4, min(1.8, float(atk_banners) / max(1.0, float(garrison or 1) * 2.0)))
    step_pace = float(pace) * w_mult * (1.0 + float(learn_bonus or 0.0))
    sortie_p = SIEGE_SORTIE_P + float(intr_bonus or 0.0)
    prog = 0.0
    for d in range(invest_day + 1, day_ord + 1):
        prog += step_pace * (
            1 + (1 if h01(f"siege_surge|{war_id}|{d}") < SIEGE_SURGE_P
                 else 0))
        if can_sortie and d % 7 == sortie_stag and \
                h01(f"siege_sortie|{war_id}|{d}") < sortie_p:
            prog -= bite
        if prog < 0:
            prog = 0
    return max(0, int(prog) - int(setback))


def _assault_day(war_id, day_ord):
    """The attacker's weekly council of ladders — its own stagger, offset
    so it can never share a day with the campaign battle (+5) or the
    garrison's sorties (+3)."""
    return day_ord % EVAL_PERIOD_DAYS == \
        (zlib.crc32(war_id.encode()) + 5) % EVAL_PERIOD_DAYS


def siege_state(war):
    """The recorded siege blob, or None. Callers treat it as read-only."""
    sg = _det(war.get("detail")).get("siege") or None
    return sg if sg and sg.get("invest_day") else None


def siege_garrison_of(conn, goal, target_loc="", state=None, leaguer_prep=None):
    """Compute siege garrison and wall-holder facts for `goal` (Knights P4b).
    On the player's seat, the Captain of the Guard (or the best hall knight
    at home when the captain is captured, dead, or away) holds the walls,
    adding +0/+25/+50 banners by martial band and enabling garrison sorties."""
    from db import captain as _cap, finance_engine as _fe, finance_military as _fm
    if state is None:
        state = _fe._load_state(conn)
    grow = _one(conn, "MATCH (t:TitleNode {id: $t}) RETURN "
                      "coalesce(t.military_strength, 0), t.tier, t.name",
                {"t": goal})
    residue = int(grow[0]) if grow else 0
    gtier = grow[1] if grow else "Count"
    gname = (grow[2] if grow else "") or goal
    garrison = max(GARRISON_MIN, int(residue * GARRISON_SHARE))
    garrison += _fm.garrison_bonus(state, goal, conn=conn)

    _pid, ptitles = _player_and_titles(conn)
    fid = ((_cap._resolve_fort_id(conn, target_loc) if target_loc else None)
           or (_fort_in_county(conn, target_loc) if target_loc else None)
           or _county_fort(conn, goal) or "")
    wall = _cap.siege_wall_defense(conn, goal, fort_id=fid or target_loc, state=state) or {}
    is_player = goal in (ptitles or []) or wall.get("holder_role") != "npc"
    cap_b = int(wall.get("banners") or 0)
    cast = {}
    if fid:
        try:
            from db import castellans as _cst
            fn = getattr(_cst, "castellan_siege_defense", None)
            if callable(fn): cast = fn(conn, state, fid) or {}
        except Exception: pass
    cast_b = int(cast.get("banners") or 0)
    if cast.get("cid") and cast.get("cid") == wall.get("holder_cid"):
        officer_b = max(cap_b, cast_b)
        cast_b = max(0, officer_b - cap_b)
    else:
        officer_b = cap_b + cast_b
    garrison = max(GARRISON_MIN, garrison + officer_b)
    if is_player and (leaguer_prep or {}).get("levy_in"): garrison = int(garrison * LEVY_IN_GARRISON_MULT)
    return {"garrison": garrison, "tier": gtier, "name": gname, "player": bool(is_player),
            "wall_holder": wall.get("holder_cid") or "", "wall_holder_role": wall.get("holder_role") or ("none" if is_player else "npc"),
            "wall_band": wall.get("band") or "", "captain_banners": cap_b, "castellan_cid": cast.get("cid") or "",
            "castellan_banners": cast_b, "castellan_betrayal_risk": bool(cast.get("betrayal_risk")),
            "can_sortie": bool(wall.get("can_sortie", not is_player))}


def town_watch_of(conn, town_id):
    """The town watch term of a town stage's garrison (R12): what the town really has - its living residents
    (town_growth._residents) - never a second roster."""
    from db import town_growth as _tg
    souls = set()
    for cs in _tg._residents(conn, town_id).values():
        souls |= set(cs or ())
    return max(TOWN_WATCH_MIN, int(round(len(souls) * TOWN_WATCH_PER_SOUL)))


def _town_supply(conn, fort_id, garrison, default):
    """Town stage larder: county store food divided by town_mouths * 0.5 + garrison * 1.0."""
    try:
        from db import econ as _econ
        st = _econ.load(conn)
        cid = _county_of(conn, fort_id) if st.get("seeded_day") else None
        if cid:
            pd = _econ.food_pd(_econ.county(st, cid)["stock"])
            burn = max(1, int(round(int(_econ._county_meta(st, cid)[0] or 0) * 0.5 + int(garrison))))
            return max(SIEGE_MIN_DAYS, min(SIEGE_MAX_DAYS, pd // burn))
    except Exception as exc:
        print(f"[war] town larder read skipped: {exc}")
    return int(default)


def _sync_larder(conn, econ_st, fid):
    from db import econ as _econ
    fn = getattr(_econ, "sync_larder", None)
    if callable(fn): fn(conn, econ_st, fid)
    elif conn is not None and fid:
        try:
            conn.execute("MATCH (l:LocationNode {id: $f}) SET l.larder = $v", {"f": fid, "v": int(_econ.barn_food_pd(econ_st, fid))})
        except Exception:
            pass


def _fort_civ_mouths(conn, fort_id):
    """Living household, guests & refugees in `fort_id` (0/1/2-hop CONTAINS, no *0..)."""
    if not fort_id: return 0
    souls, skip = set(), ("Town", "City", "Village", "County")
    for q in ("MATCH (c:Character)-[:LOCATED_IN]->(f:LocationNode {id: $f}) WHERE coalesce(c.is_dead, false) = false RETURN c.id, ''",
              "MATCH (f:LocationNode {id: $f})-[:CONTAINS]->(r:LocationNode)<-[:LOCATED_IN]-(c:Character) WHERE coalesce(c.is_dead, false) = false RETURN c.id, coalesce(r.type, '')",
              "MATCH (f:LocationNode {id: $f})-[:CONTAINS]->(r1:LocationNode)-[:CONTAINS]->(r2:LocationNode)<-[:LOCATED_IN]-(c:Character) WHERE coalesce(c.is_dead, false) = false RETURN c.id, coalesce(r1.type, '')"):
        souls.update(cid for cid, lt in _rows(conn, q, {"f": fort_id}) if lt not in skip)
    return len(souls)


def _siege_daily_burn(sg):
    gar = max(1, int(sg.get("garrison") or 0))
    civ = max(0, int(sg.get("town_mouths" if sg.get("stage") == "town" else "civ_mouths") or 0))
    r_mult = RATION_BURN.get(str(sg.get("ration_tier") or "full"), 1.0)
    disc = max(0.0, min(0.12, float(sg.get("stew_disc") or 0.0)))
    return max(1, int(round((gar * 1.0 + civ * 0.5) * r_mult * (1.0 - disc)))), gar + civ, r_mult


def _siege_temp_c(conn, cid, day_ord):
    try:
        from db import weather as _w
        clim = (_w.climate_table(conn).get("counties") or {}).get(cid or "")
        if clim: return float(_w.county_temperature(clim, _date_cls.fromordinal(int(day_ord)).month, 720))
    except Exception:
        pass
    return 0.0 if _date_cls.fromordinal(int(day_ord)).month in (12, 1, 2) else 10.0


def _maybe_siege_mini_event(war, sg, ha, day_ord):
    if day_ord - int(sg.get("last_event_day") or 0) < SIEGE_EVENT_COOLDOWN or h01(f"siege_ev|{war['id']}|{day_ord}") >= SIEGE_EVENT_P:
        return None
    kind, adm, ddm, sb, acf, dcf, halve_cf, text = SIEGE_MINI_EVENTS[int(h01(f"siege_ev_pick|{war['id']}|{day_ord}") * len(SIEGE_MINI_EVENTS)) % len(SIEGE_MINI_EVENTS)]
    if kind == "camp_flux":
        l_trim = 1.0 - min(0.50, float(sg.get("learn_bonus") or 0.0) * 5.0)
        adm, acf = round(adm * l_trim, 2), acf * l_trim
    sg["atk_morale"] = round(max(0.0, min(100.0, float(sg.get("atk_morale", 75.0)) + adm)), 2)
    sg["def_morale"] = round(max(0.0, min(100.0, float(sg.get("def_morale", 75.0)) + ddm)), 2)
    if sb: sg["setback"] = int(sg.get("setback") or 0) + sb
    cas_a = min(int(ha["banners"]) - 1, max(1, int(int(ha["banners"]) * acf))) if (acf > 0 and int(ha.get("banners") or 0) > 1) else 0
    if dcf > 0 and int(sg.get("garrison") or 0) > 1:
        sg["garrison"] = max(1, int(sg["garrison"]) - max(1, int(int(sg["garrison"]) * dcf)))
    if halve_cf: sg["camp_food_pd"] = int(sg.get("camp_food_pd") or 0) // 2
    sg["last_event_day"] = day_ord
    sg["recent_events"] = (list(sg.get("recent_events") or []) + [{"day": day_ord, "kind": kind, "text": text}])[-8:]
    return kind, text, cas_a


def _ai_withdraw_siege(conn, war, ha, day_ord, reason, events):
    _lift_siege(conn, war, day_ord)
    home = _host_home(conn, ha)
    if war.get("tier") == "A":
        try:
            from db import host_orders as _ho
            stance = (_ho.effective_order(ha, day_ord).get("stance") or "seek")
            _ho._ai_order(conn, ha, "withdraw", stance, day_ord)
        except Exception:
            pass
        ha_now = (_hosts_of(conn, war["id"]) or {}).get("attacker") or ha
        if home and _host_place(conn, ha_now) != home:
            _start_march(conn, war, ha_now, _det(ha_now["detail"]), _host_place(conn, ha_now), home, day_ord)
    else:
        det_h = _det(ha.get("detail"))
        det_h.pop("march_done", None)
        det_h["ai_withdrew_day"] = int(day_ord)
        conn.execute("MATCH (h:HostNode {id: $id}) SET h.state = 'camped', h.loc_id = $loc, "
                     "h.target_loc = '', h.detail = $d",
                     {"id": ha["id"], "loc": home or ha.get("loc_id") or "", "d": json.dumps(det_h)})
    if abs(int(war.get("score") or 0)) <= 15:
        cur = _war_now(conn, war["id"])
        if cur and cur.get("status") == "raging":
            if _player_belligerent(conn, cur) == "defender":
                try:
                    from db import peace_terms as _pt; _pt.maybe_ai_offer(conn, cur, day_ord)
                except Exception:
                    pass
            elif not player_war_side(conn, cur):
                _make_peace(conn, cur, "white", day_ord, events)


def _curtain_stands(conn, fort_blob, fort_id, title=""):
    """P11 F7: has this castle a curtain of its own (castle_envelope.curtain_built: walled at birth, or the walls
    work on its title's book)? Without one its outer arc IS the town wall: there is no outer gate to go at."""
    from db import castle_envelope as _ce, castle_tier as _ct, finance_engine as _fe, finance_military as _fm
    book = _fm._book(_fe._load_state(conn), title) if title else None
    return _ce.curtain_built(fort_blob, {"walls": int((book or {}).get("walls", 0))}, fort_id=fort_id,
                             tier=_ct.castle_tier(conn, fort_id))


def siege_stage_plan(conn, det, fort_id, want="", title=""):
    """How a host sitting down before `fort_id` begins (P11): the town stage when its seat town is joined to or holds
    the castle (seat_form 'joined' | 'citadel', on the fort's blob), its wall is BUILT (raid_burn.is_walled) and it
    is not already occupied in this war; `want` 'outer_gate' (the order's approach) skips the town at a JOINED castle
    whose own curtain stands (F7; `title` the castle's, for its walls book). Every other fort: one castle stage, as
    before. -> the sg fields."""
    out = {"stage": "castle", "stage_loc": fort_id or "", "town_loc": "", "seat_form": "separate",
           "approach": "castle"}
    if not fort_id:
        return out
    try:
        from db import raid_burn, town_plots
        fb = town_plots._node(conn, fort_id)[0]
        form, town = fb.get("seat_form") or "separate", fb.get("seat_town_id") or ""
        out["seat_form"] = form
        if form not in ("joined", "citadel") or not town:
            return out
        out["town_loc"] = town
        tb, ttyp, tname = town_plots._node(conn, town)
        out["town_name"] = _collapse_name(tname or town)
        if town in (det.get("occupied_settlements") or {}) or not raid_burn.is_walled(tb, conn, town, ttyp, tname):
            return out
        if want == "outer_gate" and form == "joined" and _curtain_stands(conn, fb, fort_id, title):
            out["approach"] = "outer_gate"
            return out
        # P11 F7: the town wall's real level (P10: ditch and palisade 1, stone 2); a walled town is at least 1
        from db import generate_on_demand as _god
        lvl = town_plots.wall_level(tb, _god.load_cached_layout(town), city=(ttyp == "City"))
        out.update(stage="town", stage_loc=town, approach="town", town_wall_level=max(1, int(lvl or 0)))
    except Exception as exc:
        print(f"[war] siege stage of {fort_id} unread: {exc}")
    return out


def raid_in_county(conn, war, ha):
    """Is the raiding party among the raided county's fields: its ride landed
    (march_done), it stands camped, and where it stands is in the raided
    county (a party that turned for home and got there is not)? Recorded
    facts only."""
    if not ha or ha.get("state") != "camped" or not ha.get("loc_id"):
        return False
    if not _det(ha.get("detail")).get("march_done"):
        return False
    goal = _one(conn, "MATCH (t:TitleNode {id: $t})-[:CAPITAL_LOCATION]->"
                      "(l:LocationNode) RETURN l.id", {"t": war["goal_title"]})
    return bool(goal) and _county_of(conn, ha["loc_id"]) == goal[0]


def _raid_pass(conn, war, day_ord, events):
    """R1, daily for a raid in place of the siege: a Tier-B party's ledger ride
    lands RAID_RIDE_DAYS after its muster, in the raided county (its fort the
    place, so the economy sees raiders there: they forage and ravage, as any
    host in enemy land - econ_war.hosts_eat). A Tier-A party rides the real
    road (_march_pass) and lands the same way. No investment, no occupation."""
    hosts = _hosts_of(conn, war["id"])
    ha = hosts.get("attacker")
    if not ha or ha["state"] != "camped" or int(ha["banners"]) <= 0:
        return
    det_h = _det(ha["detail"])
    if det_h.get("raid_arrived_day"):
        return
    det = _det(war["detail"])
    if war.get("tier") == "A":
        # The real road landed it (march_done, at its order's fort): the news
        # is the raid's, once, if that fort is in the raided county.
        if not (det_h.get("march_done") and raid_in_county(conn, war, ha)):
            return
        det_h["raid_arrived_day"] = day_ord
        conn.execute("MATCH (h:HostNode {id: $id}) SET h.detail = $d",
                     {"id": ha["id"], "d": json.dumps(det_h)})
    else:
        if int(ha["created_day"] or 0) + RAID_RIDE_DAYS > day_ord:
            return
        loc = _county_fort(conn, war["goal_title"]) or ""
        det_h["march_done"] = True
        det_h["raid_arrived_day"] = day_ord
        conn.execute("MATCH (h:HostNode {id: $id}) SET h.loc_id = $loc, "
                     "h.detail = $d",
                     {"id": ha["id"], "loc": loc, "d": json.dumps(det_h)})
    # P9 (R13): the raiders BURN houses - a handful, near their side of the border (raid_burn); the houses ride the
    # same word to the lord (the event text names them). Never raises: a failed burn leaves the raid as it was.
    burnt_txt = ""
    try:
        from db import raid_burn
        hd = hosts.get("defender")
        crow = _one(conn, "MATCH (t:TitleNode {id: $t})-[:CAPITAL_LOCATION]->"
                          "(l:LocationNode) WHERE l.type = 'County' RETURN l.id",
                    {"t": war["goal_title"]})
        burnt = raid_burn.burn_for_raid(
            conn, war, int(ha["banners"]),
            int(hd["banners"]) if hd and hd["state"] != "disbanded" and hd["banners"] else 0,
            crow[0] if crow else "", day_ord,
            origin_loc=_county_fort(conn, war["attacker_title"]) or "",
            by=_strip(det.get("atk_name", "a neighbour")))
        if burnt:
            burnt_txt = " " + "; ".join(
                f"{p['burnt']} {'house' if p['burnt'] == 1 else 'houses'} burnt in {_strip(p['name'])}"
                for p in burnt["places"]) + "."
    except Exception as exc:
        print(f"[war] raid burn skipped: {exc}")
    _mint_event(conn, war, "war_raid_in", day_ord,
                f"Riders of {_strip(det.get('atk_name', 'a neighbour'))} are "
                f"burning and driving off cattle in "
                f"{_strip(det.get('goal_name', 'the border country'))}." + burnt_txt)


def _siege_pass(conn, war, day_ord, events):
    """Daily: invest when the host arrives, then derive the works and land
    only the days that change the ledger (storm, fall). Crash-replay safe:
    every write is guarded by a recorded day."""
    if _is_raid(war):
        return _raid_pass(conn, war, day_ord, events)   # R1: no siege
    hosts = _hosts_of(conn, war["id"])
    ha = hosts.get("attacker")
    if not ha or ha["state"] == "disbanded" or int(ha["banners"]) <= 0:
        return
    det = _det(war["detail"])
    sg = det.get("siege") or {}
    if sg.get("fallen_day"):
        return   # the prize is taken; the host holds what it won

    if not sg.get("invest_day"):
        det_h = _det(ha["detail"])
        target_title, target_loc = war["goal_title"], ""
        if war.get("tier") == "A":
            # Realm Statecraft 1.4: only a host ADVANCING sits down, and only
            # before the fort its order names (hold and withdraw never do).
            from db import host_orders
            order = host_orders.effective_order(ha, day_ord)
            if order.get("kind") != "advance" or ha["state"] != "camped":
                return
            dest = order_dest(conn, war, ha, order)
            at = (ha.get("loc_id") == dest) if dest \
                else bool(det_h.get("march_done"))
            if not at:
                return     # the real march has not landed before the walls
            target_loc = dest or ""
            target_title = order.get("target_title") or war["goal_title"]
        elif int(det_h.get("ai_withdrew_day") or 0) > 0:
            return   # Tier-B host tactfully withdrew; do not re-invest next day
        elif ha["state"] == "camped" and det_h.get("march_done"):
            pass
        elif ha["state"] == "camped" and \
                int(ha["created_day"] or 0) + MARCH_FALLBACK_DAYS <= day_ord:
            pass   # Tier-B: the ledger march
        else:
            return
        if target_title in (det.get("taken") or []):
            return   # already occupied in this war — do not re-invest
        goal = target_title
        from db import finance_engine as _fe, finance_military as _fm
        state = _fe._load_state(conn)
        prep = det.get("leaguer_prep") or {}
        ginfo = siege_garrison_of(conn, goal, target_loc=target_loc,
                                  state=state, leaguer_prep=prep)
        garrison = int(ginfo["garrison"])
        gtier = ginfo["tier"]
        fort0 = target_loc or _county_fort(conn, goal) or ""
        stg = siege_stage_plan(conn, det, fort0,
                               want=(order.get("approach") or "") if war.get("tier") == "A" else "", title=goal)
        town_stage = stg["stage"] == "town"
        if town_stage:
            stg["castle_garrison"] = garrison
            stg["town_watch"] = town_watch_of(conn, stg["town_loc"])
            garrison += stg["town_watch"]
        civ_mouths = _fort_civ_mouths(conn, fort0)
        wall_lvl = int(stg.get("town_wall_level") or TOWN_WALL_LEVEL) if town_stage else _effective_wall_level(
            conn, state, goal, (_fm._book(state, goal) or {}).get("walls", 0))
        mp0 = {"moat": False, "palisade": False} if town_stage else _fort_moat_palisade(conn, fort0)
        stew_d = round(_stewardship_disc(conn, goal), 4)
        sg = {"invest_day": day_ord, "garrison": garrison, "civ_mouths": civ_mouths, "town_mouths": 0,
              "wall_level": wall_lvl, "supply": siege_supply_days(gtier), "setback": 0,
              "ration_tier": "full", "atk_morale": 75.0, "def_morale": 75.0,
              "last_drain_day": day_ord, "drained_days": 0, "last_event_day": day_ord,
              "recent_events": [], "camp_food_pd": 0,
              "moat": bool(mp0["moat"]), "palisade": bool(mp0["palisade"]),
              "stew_disc": stew_d,
              "intr_bonus": round(_sortie_intrigue_bonus(conn, goal, ginfo.get("wall_holder") or ""), 4),
              "learn_bonus": round(_siege_learning_bonus(conn, war["attacker_title"], ha.get("commander_cid") or ""), 4),
              "wall_holder": ginfo["wall_holder"], "wall_holder_role": ginfo["wall_holder_role"],
              "wall_band": ginfo["wall_band"], "captain_banners": ginfo["captain_banners"],
              "can_sortie": ginfo["can_sortie"]}
        if target_loc:
            sg["target_loc"] = target_loc
            sg["target_title"] = goal
            if goal != war["goal_title"]:
                sg["target_name"] = _collapse_name(ginfo["name"] or goal)
        if ginfo["player"]:
            sg["player"] = True
            sg["pace"] = SIEGE_PLAYER_PACE
            sg["supply"] = SIEGE_PLAYER_SUPPLY + (PROVISIONS_SUPPLY_DAYS if prep.get("provisions") else 0)
        econ_seeded, econ_st = False, None
        try:
            from db import econ as _econ
            econ_st = _econ.load(conn)
            econ_seeded = bool(econ_st.get("seeded_day"))
            fort_id = target_loc or _county_fort(conn, goal) or ""
            if econ_seeded and fort_id and fort_id in (econ_st.get("barns") or {}):
                if ginfo["player"] and prep.get("provisions"):
                    _apply_prep_provisions(conn, war["id"], econ_st=econ_st, save_econ=True)
                barn_pd = _econ.barn_food_pd(econ_st, fort_id)
                c_burn = max(1, int(round((int(ginfo["garrison"]) * 1.0 + civ_mouths * 0.5) * (1.0 - stew_d))))
                sg["supply"] = max(SIEGE_MIN_DAYS, min(SIEGE_MAX_DAYS, barn_pd // c_burn))
                sg["days_left"] = barn_pd // c_burn
        except Exception as exc:
            print(f"[war] siege barn supply read skipped: {exc}")
        if town_stage:
            sg["castle_supply"] = sg["supply"]
            sg["supply"] = _town_supply(conn, fort0, garrison, sg["supply"]) \
                + _fm.SUPPLY_PER_WALL * int(stg.get("town_wall_level") or TOWN_WALL_LEVEL)
            cid0 = _county_of(conn, fort0) if econ_seeded else None
            if cid0 and econ_st is not None:
                from db import econ as _econ
                sg["town_mouths"] = int(_econ._county_meta(econ_st, cid0)[0] or 0)
                t_burn = max(1, int(round((garrison * 1.0 + sg["town_mouths"] * 0.5) * (1.0 - stew_d))))
                sg["days_left"] = _econ.food_pd(((econ_st.get("counties") or {}).get(cid0) or {}).get("stock") or {}) // t_burn
            else:
                sg["days_left"] = sg["supply"]
        else:
            sg["supply"] += _fm.supply_bonus(state, goal)
            if "days_left" not in sg:
                sg["days_left"] = sg["supply"]
        if stg["approach"] == "outer_gate":
            sg["pace"] = float(sg.get("pace") or 1.0) * OUTER_GATE_PACE_MULT
        if town_stage and not sg.get("target_loc"):
            sg["target_loc"] = fort0
        sg.update(stg)
        det["siege"] = sg
        conn.execute("BEGIN TRANSACTION")
        try:
            conn.execute("MATCH (w:WarNode {id: $id}) SET w.detail = $d",
                         {"id": war["id"], "d": json.dumps(det)})
            conn.execute("MATCH (h:HostNode {id: $id}) SET "
                         "h.state = 'besieging', h.garrison = $g, "
                         "h.siege_supply = $s",
                         {"id": ha["id"], "g": int(sg["garrison"]),
                          "s": int(sg["supply"])})
            conn.execute("COMMIT")
        except Exception as exc:
            try:
                conn.execute("ROLLBACK")
            except Exception:
                pass
            print(f"[war] investment rolled back: {exc}")
            return
        _mint_event(conn, war, "war_siege", day_ord,
                    f"The host of {_strip(det.get('atk_name', ''))} has "
                    f"sat down before "
                    + (f"the town walls of {_strip(sg['town_name'])}" if town_stage else
                       _strip(sg.get('target_name') or det.get('goal_name', 'the prize')))
                    + "; the gates are shut and the fields around are theirs.")
        if econ_seeded and econ_st is not None:
            try:
                from db import econ as _econ, econ_war as _ew
                _ew.sync_siege_lines(conn, econ_st)
                _econ.save(conn, econ_st)
            except Exception as exc:
                print(f"[war] siege_cut invest sync skipped: {exc}")
        _clear_siege_cache()
        return

    invest = int(sg["invest_day"])
    ap = det.get("assault_pending") or {}
    if ap and int(ap.get("day") or 0) < day_ord:
        try:
            resolve_armed_assault(conn, war, events)
        except Exception as exc:
            print(f"[war] escalade sweep skipped: {exc}")
        return

    can_sortie = bool(sg.get("can_sortie", True))
    if sg.get("player"):
        try:
            from db import captain as _cap
            can_sortie = _cap.can_sortie(
                conn, title_id=sg.get("target_title") or war.get("goal_title"),
                fort_id=sg.get("target_loc"))
            sg["can_sortie"] = can_sortie
        except Exception:
            pass
    intr_b = float(sg.get("intr_bonus") or 0.0)
    prog = siege_progress_at(war["id"], invest, day_ord, int(sg.get("garrison") or 0),
                             int(sg.get("setback") or 0), pace=float(sg.get("pace") or 1.0),
                             can_sortie=can_sortie, wall_level=int(sg.get("wall_level") or 0),
                             atk_banners=int(ha.get("banners") or 0),
                             moat=bool(sg.get("moat")),
                             learn_bonus=float(sg.get("learn_bonus") or 0.0),
                             intr_bonus=intr_b)
    fort_id = sg.get("target_loc") or _county_fort(conn, sg.get("target_title") or war["goal_title"]) or ""
    dest_cid = _county_of(conn, fort_id) or ""
    has_cur = sg.get("last_drain_day") is not None
    last_d, drained, elapsed = (int(sg["last_drain_day"]) if has_cur else invest), int(sg.get("drained_days") or 0), max(0, day_ord - invest)
    due = max(0, day_ord - last_d) if has_cur else elapsed
    if has_cur and (elapsed - drained) > due:
        due = elapsed - drained
    winter = _siege_temp_c(conn, dest_cid, day_ord) <= 2.0
    from db import econ as _econ, econ_catalog as _ec
    econ_st = _econ.load(conn) if (due > 0 or sg.get("days_left") is None) else {}
    h_hungry = int(((econ_st.get("hosts") or {}).get(ha["id"]) or {}).get("hungry_weeks") or 0) > 0
    c_bare = bool(econ_st.get("seeded_day") and dest_cid and _econ.food_pd(((econ_st.get("counties") or {}).get(dest_cid) or {}).get("stock") or {}) <= 0)
    starving_atk = bool((h_hungry or c_bare) and int(sg.get("camp_food_pd") or 0) <= 0)
    if due > 0:
        burn, total_mouths, r_mult = _siege_daily_burn(sg)
        econ_dirty, empty_days, drained_live = False, 0, False
        if econ_st.get("seeded_day"):
            if sg.get("stage") == "town" and isinstance((econ_st.get("counties") or {}).get(dest_cid), dict):
                crec = econ_st["counties"][dest_cid]
                have_pd = _econ.food_pd(crec.get("stock") or {})
                empty_days = max(0, due - min(due, have_pd // burn))
                if have_pd > 0:
                    _ec.eat_from_stock(crec["stock"], burn * due, drop_zero=True)
                    _econ.reprice_county(econ_st, dest_cid); econ_dirty = True
                rem_pd = _econ.food_pd(crec.get("stock") or {})
                sg["days_left"], drained_live = (rem_pd // burn if rem_pd > 0 else 0), True
            elif sg.get("stage") != "town" and fort_id and fort_id in (econ_st.get("barns") or {}):
                ale_w = round(ALE_PER_MOUTH_DAY * total_mouths * r_mult * due, 2)
                if ale_w > 0 and _econ.barn_take(econ_st, fort_id, "ale_cask", ale_w) > 0:
                    econ_dirty = True
                have_pd = _econ.barn_food_pd(econ_st, fort_id)
                empty_days = max(0, due - min(due, have_pd // burn))
                if have_pd > 0:
                    _econ.barn_eat(econ_st, fort_id, burn * due); econ_dirty = True
                _sync_larder(conn, econ_st, fort_id)
                rem_pd = _econ.barn_food_pd(econ_st, fort_id)
                sg["days_left"], drained_live = (rem_pd // burn if rem_pd > 0 else 0), True
        if not drained_live:
            sg["days_left"] = max(0, int(sg.get("supply") or 0) - elapsed)
            empty_days = min(due, max(0, elapsed - int(sg.get("supply") or 0)))
        sg["last_drain_day"], sg["drained_days"] = day_ord, drained + due
        try: from db import finance_engine as _fe_u; u_def = int(((_fe_u._load_state(conn).get("unrest") or {}).get(sg.get("target_title") or war["goal_title"])) or 0)
        except Exception: u_def = 0
        def_m = float(sg.get("def_morale", 75.0)) + RATION_MORALE_DAILY.get(str(sg.get("ration_tier") or "full"), 0.0) * due - 4.0 * empty_days - 0.015 * u_def * due
        atk_m = float(sg.get("atk_morale", 75.0)) - (0.6 * due if winter else 0.0) - (2.5 * due if starving_atk else 0.0)
        if prog >= BREACH_THRESHOLD and not sg.get("breached"):
            sg["breached"] = True; def_m -= 8.0
        if can_sortie and day_ord % 7 == (zlib.crc32(war["id"].encode()) + 3) % 7 and h01(f"siege_sortie|{war['id']}|{day_ord}") < (SIEGE_SORTIE_P + intr_b):
            def_m += 6.0; atk_m -= 6.0
        sg["def_morale"], sg["atk_morale"] = round(max(0.0, min(100.0, def_m)), 2), round(max(0.0, min(100.0, atk_m)), 2)
        ev_res = _maybe_siege_mini_event(war, sg, ha, day_ord)
        if econ_st.get("seeded_day") and ha.get("state") == "besieging":
            try:
                from db import supply_carts as _sc
                if _sc.dispatch_supply_cart(conn, econ_st, war, ha, sg, day_ord): econ_dirty = True
            except Exception as exc:
                print(f"[war] supply cart dispatch skipped: {exc}")
        if econ_dirty: _econ.save(conn, econ_st)
        det["siege"] = sg
        conn.execute("MATCH (w:WarNode {id: $id}) SET w.detail = $d", {"id": war["id"], "d": json.dumps(det)})
        if ev_res and ev_res[2] > 0:
            conn.execute("MATCH (h:HostNode {id: $id}) SET h.banners = h.banners - $c", {"id": ha["id"], "c": int(ev_res[2])})
            _siege_company_losses(conn, war, ha, int(ev_res[2]), day_ord)
        if ev_res:
            _mint_event(conn, war, f"war_siege_{ev_res[0]}", day_ord, ev_res[1])
            if isinstance(events, list): events.append(ev_res[1])
            try:
                if player_war_side(conn, war):
                    from db import finance_engine as _fe, finance_sweep as _fsw
                    fst = _fe._load_state(conn); _fsw.push_tiding(fst, ev_res[1]); _fe._save_state(conn, fst)
            except Exception:
                pass
    larder_empty_now = int(sg.get("days_left") if sg.get("days_left") is not None else sg.get("supply", 1)) <= 0
    def_m_now = float(sg.get("def_morale", 75.0))
    if def_m_now <= 0.0 or (larder_empty_now and def_m_now <= 25.0):
        _siege_fall(conn, war, det, sg, ha, day_ord, events, how="hunger")
        return
    if _assault_wants(war, sg, day_ord, prog):
        if ap and int(ap.get("day") or 0) == day_ord: return
        _resolve_assault(conn, war, det, sg, ha, day_ord, prog, events)
        return
    _pid, _ptids = _player_and_titles(conn)
    if war.get("attacker_title") not in set(_ptids or ()) and _player_belligerent(conn, war) != "attacker":
        try:
            from db import ruler_ai as _rai
            grow = _one(conn, "MATCH (t:TitleNode {id: $t}) RETURN coalesce(t.gold, 0)", {"t": war["attacker_title"]})
            if _rai.should_lift_siege(sg, ha, day_ord - invest, prog, int(grow[0]) if grow else 0, starving_atk, winter):
                _ai_withdraw_siege(conn, war, ha, day_ord, "ai_retreat", events)
        except Exception as exc:
            print(f"[war] AI siege retreat check skipped: {exc}")


def gate_open_live(sg):
    """C8: True while a traitor's opened gate (sg['gate_opened'], stamped by
    plot_betray.strike_open_gate) waits for the besiegers' storm - spent by the
    first assault that lands on it."""
    go = (sg or {}).get("gate_opened")
    return isinstance(go, dict) and not go.get("spent")


def _assault_wants(war, sg, day_ord, prog):
    """The attacker's appetite for ladders today — pure; the arm hook and
    the inline path must agree, so they share it."""
    if gate_open_live(sg):
        # C8: a traitor has unbarred the gate - the besiegers come at once
        # (the one-assault-a-day guard below still holds).
        return int(sg.get("last_assault_day") or 0) < day_ord
    if not _assault_day(war["id"], day_ord):
        return False
    if prog < SIEGE_ASSAULT_MIN:
        return False
    if int(sg.get("last_assault_day") or 0) >= day_ord:
        return False
    p = SIEGE_ASSAULT_P * (DEFIED_ASSAULT_MULT if sg.get("defied") else 1.0)
    if prog >= BREACH_THRESHOLD:
        p = min(0.95, p * 2.0)
    return h01(f"siege_assault|{war['id']}|{day_ord}") < p


def _siege_company_losses(conn, war, host, cas, day_ord):
    b = int((host or {}).get("banners") or 0)
    if cas <= 0 or b <= 0 or _is_raid(war): return
    try:
        from db import finance_engine as _fe, finance_military as _fm
        fst, tid = _fe._load_state(conn), host.get("owner_title")
        if tid and _fm.company_men(fst, tid):
            _fm.apply_company_losses(fst, tid, cas / float(b), conn=conn, day_ord=day_ord)
            _fe._save_state(conn, fst)
    except Exception as exc: print(f"[war] siege company losses skipped: {exc}")


def _effective_wall_level(conn, state, title_id, raw_lvl):
    """Effective wall level by works['built']['walls']['condition'] (default 100): >=40 raw, 1..39 raw-1, <=0 0."""
    raw = max(0, int(raw_lvl or 0))
    if raw <= 0 or conn is None or not title_id: return raw
    try:
        from db import manpower as _mp_w
        lids = dict.fromkeys(x for x in (_mp_w.county_of_title(conn, title_id), _county_fort(conn, title_id)) if x)
    except Exception:
        return raw
    for lid in lids:
        try:
            row = _one(conn, "MATCH (l:LocationNode {id: $id}) RETURN l.blob", {"id": lid})
            w_rec = ((_det(row[0]).get("works") or {}).get("built") or {}).get("walls") if row else None
            if isinstance(w_rec, dict) and "condition" in w_rec:
                c = int(w_rec["condition"])
                return raw if c >= 40 else (0 if c <= 0 else max(0, raw - 1))
        except Exception:
            continue
    return raw


def _resolve_assault(conn, war, det, sg, ha, day_ord, prog, events):
    """One storm, keyed to its day — the inline weekly path, the escalade
    scene, and the day-late sweep all land here. Returns the outcome."""
    # (finances II: the retinue/drill/walls placeholder)
    from db import finance_engine as _fe, finance_military as _fm
    state = _fe._load_state(conn)
    town_stage = sg.get("stage") == "town"          # P11: the town wall's own level, not the castle's
    outer = sg.get("approach") == "outer_gate"
    goal_t = sg.get("target_title") or war.get("goal_title")
    fort_id = sg.get("target_loc") or _county_fort(conn, goal_t) or ""
    eff_wall = _effective_wall_level(conn, state, goal_t, (_fm._book(state, goal_t) or {}).get("walls", 0))
    mp = {"moat": False, "palisade": False} if town_stage else (
        {"moat": bool(sg["moat"]), "palisade": bool(sg["palisade"])} if ("moat" in sg and "palisade" in sg)
        else _fort_moat_palisade(conn, fort_id))
    walls = 2.0 - prog / 100.0 + (
        _fm.WALLS_PER_LEVEL * int(sg.get("town_wall_level") or TOWN_WALL_LEVEL) if town_stage else
        _fm.WALLS_PER_LEVEL * eff_wall) \
        + (OUTER_GATE_WALLS_ADD if outer else 0.0) \
        + (0.10 if (not town_stage and eff_wall == 0 and mp["palisade"]) else 0.0)
    cas = min(int(ha["banners"]),
              int(int(ha["banners"]) * SIEGE_ASSAULT_CAS * walls))
    breach_p = min(SIEGE_BREACH_CAP,
                   SIEGE_BREACH_BASE + SIEGE_BREACH_PER_PROGRESS
                   * max(0, prog - SIEGE_ASSAULT_MIN)) \
        * (OUTER_GATE_BREACH_MULT if outer else 1.0)
    if prog >= BREACH_THRESHOLD:
        breach_p = min(BREACH_STORM_CAP, breach_p + BREACH_STORM_BONUS)
    breach_p = max(0.05, min(0.95, breach_p - (0.08 if (not town_stage and mp["moat"]) else 0.0)
                             + (float(sg.get("atk_morale", 75.0)) - float(sg.get("def_morale", 75.0))) * 0.002))
    # C8 (user c8.1): the traitor's unbarred gate adds GATE_OPENED_BREACH to
    # the outer-wall breach; the first storm that meets it spends it (the gate
    # is barred again after). The same keyed roll decides, so the gate only
    # moves the threshold.
    roll = h01(f"siege_breach|{war['id']}|{day_ord}")
    via_gate = False
    if gate_open_live(sg):
        via_gate = breach_p <= roll < breach_p + GATE_OPENED_BREACH
        sg["gate_opened"]["spent"] = True
        sg["gate_opened"]["spent_day"] = day_ord
        sg["gate_opened"]["breach"] = bool(via_gate)
        breach_p = min(1.0, breach_p + GATE_OPENED_BREACH)
    sg["last_assault_day"] = day_ord
    det.pop("assault_pending", None)   # the armed fact is spent
    if roll < breach_p:
        if not via_gate:
            _damage_wall_work(conn, goal_t, fort_id, town_stage, sg.get("town_loc") or "", drop=40)
        det["siege"] = sg
        _siege_fall(conn, war, det, sg, ha, day_ord, events,
                    how="betrayal" if via_gate else "storm", cas=cas)
        if cas > 0:
            _siege_company_losses(conn, war, ha, cas, day_ord)
        return {"breached": True, "cas": cas, "day": day_ord,
                "via_gate": bool(via_gate), "town_fell": town_stage}
    sg["setback"] = int(sg.get("setback") or 0) - SIEGE_ASSAULT_TEACH
    sg["atk_morale"] = round(max(0.0, float(sg.get("atk_morale", 75.0)) - 8.0), 2)
    sg["def_morale"] = round(min(100.0, float(sg.get("def_morale", 75.0)) + 8.0), 2)
    det["siege"] = sg
    conn.execute("BEGIN TRANSACTION")
    try:
        conn.execute("MATCH (w:WarNode {id: $id}) SET w.detail = $d",
                     {"id": war["id"], "d": json.dumps(det)})
        if cas:
            conn.execute("MATCH (h:HostNode {id: $id}) "
                         "SET h.banners = h.banners - $c",
                         {"id": ha["id"], "c": cas})
        conn.execute("COMMIT")
    except Exception as exc:
        try:
            conn.execute("ROLLBACK")
        except Exception:
            pass
        print(f"[war] assault rolled back: {exc}")
        return {"breached": False, "cas": cas, "day": day_ord}
    _siege_company_losses(conn, war, ha, cas, day_ord)
    _mint_event(conn, war, "war_assault", day_ord,
                f"They stormed the walls of "
                f"{_strip(det.get('goal_name', 'the prize'))} and "
                f"were thrown back; the ditches did not go empty.")
    return {"breached": False, "cas": cas, "day": day_ord}


def resolve_armed_assault(conn, war, events):
    """An ARMED escalade resolves — from the walls scene (live) or the
    next daily pass's sweep. Same day keys as the inline path; gated
    entirely on the WRITTEN assault_pending fact."""
    det = _det(war["detail"])
    ap = det.get("assault_pending") or {}
    day_ord = int(ap.get("day") or 0)
    if not day_ord or war.get("status") != "raging":
        return None
    sg = det.get("siege") or {}

    def _clear():
        det.pop("assault_pending", None)
        conn.execute("MATCH (w:WarNode {id: $id}) SET w.detail = $d",
                     {"id": war["id"], "d": json.dumps(det)})

    if not sg.get("invest_day") or sg.get("fallen_day") \
            or int(sg.get("last_assault_day") or 0) >= day_ord:
        _clear()   # already landed, or the siege moved on under it
        return None
    hosts = _hosts_of(conn, war["id"])
    ha = hosts.get("attacker")
    if not ha or ha["state"] == "disbanded" or int(ha["banners"]) <= 0:
        _clear()
        return None
    prog = siege_progress_at(war["id"], int(sg["invest_day"]), day_ord,
                             int(sg.get("garrison") or 0),
                             int(sg.get("setback") or 0),
                             pace=float(sg.get("pace") or 1.0),
                             can_sortie=bool(sg.get("can_sortie", True)),
                             wall_level=int(sg.get("wall_level") or 0),
                             atk_banners=int(ha.get("banners") or 0),
                             moat=bool(sg.get("moat")),
                             learn_bonus=float(sg.get("learn_bonus") or 0.0),
                             intr_bonus=float(sg.get("intr_bonus") or 0.0))
    return _resolve_assault(conn, war, det, sg, ha, day_ord, prog, events)


def _siege_fall(conn, war, det, sg, ha, day_ord, events, how, cas=0):
    """The gates open — by finished works, by a made storm, or by the
    larder. One transaction: the overlay edge, the score, the host stands
    down to hold what it won. The household within is spared (doctrine:
    banners, not bodies — no named fates at a fall). Post-commit, the
    score tail may end the war on the spot. P11: a TOWN stage's fall is
    not the fort's - the survivors fall back and the castle stage begins."""
    if sg.get("stage") == "town":
        return _town_stage_fall(conn, war, det, sg, ha, day_ord, how, cas)
    if sg.get("target_title") and sg["target_title"] != war["goal_title"]:
        return _outwork_fall(conn, war, det, sg, ha, day_ord, how, cas)
    goal = war["goal_title"]
    occupier = war["attacker_title"]
    score = max(-SCORE_CAP, min(SCORE_CAP,
                                int(war["score"]) + SCORE_GOAL_FALLEN))
    sg["fallen_day"] = day_ord
    sg["how"] = how
    det["siege"] = sg
    texts = {
        "works": f"The walls of {_strip(det.get('goal_name', 'the prize'))} "
                 f"are broken and the gates stand open; the banners of "
                 f"{_strip(det.get('atk_name', ''))} fly over it.",
        "storm": f"{_strip(det.get('goal_name', 'The prize'))} is taken by "
                 f"storm; they went over the wall with the light and it "
                 f"was done by dark.",
        "betrayal": f"{_strip(det.get('goal_name', 'The prize'))} is taken "
                    f"by treachery; a gate was unbarred from within and "
                    f"the storm came through it.",
        "hunger": f"{_strip(det.get('goal_name', 'The prize'))} has opened "
                  f"its gates; the larders were empty and the well was "
                  f"low. The household is spared.",
        "yield": f"{_strip(det.get('goal_name', 'The prize'))} has yielded its "
                 f"keys; the banners of {_strip(det.get('atk_name', ''))} "
                 f"fly over it and the household is spared.",
    }
    conn.execute("BEGIN TRANSACTION")
    try:
        conn.execute("MATCH (w:WarNode {id: $id}) SET w.score = $s, "
                     "w.detail = $d",
                     {"id": war["id"], "s": score, "d": json.dumps(det)})
        conn.execute("MATCH (h:HostNode {id: $id}) SET h.state = 'camped'"
                     + (", h.banners = h.banners - $c" if cas else ""),
                     {"id": ha["id"], **({"c": cas} if cas else {})})
        if not _one(conn, "MATCH (g:TitleNode {id: $g})-[o:OCCUPIED_BY]->"
                          "(:TitleNode) WHERE o.war_id = $w RETURN o LIMIT 1",
                    {"g": goal, "w": war["id"]}):
            conn.execute("MATCH (g:TitleNode {id: $g}), "
                         "(t:TitleNode {id: $t}) "
                         "CREATE (g)-[:OCCUPIED_BY {war_id: $w, "
                         "since_day: $d}]->(t)",
                         {"g": goal, "t": occupier, "w": war["id"],
                          "d": day_ord})
        conn.execute("COMMIT")
    except Exception as exc:
        try:
            conn.execute("ROLLBACK")
        except Exception:
            pass
        print(f"[war] fall of {goal} rolled back: {exc}")
        return
    _mint_event(conn, war, "war_fall", day_ord, texts.get(how) or texts["works"])
    _draw_siege_barn(conn, war["id"], sg, goal, day_ord)
    try:
        from db import econ_war as _ew
        _ew.sync_siege_lines(conn)
    except Exception as exc:
        print(f"[war] siege_cut fall sync skipped: {exc}")
    _clear_siege_cache()
    # M8: the player's own walls fell. Only the ESCALADE (him at his
    # station when the storm comes over) can take him — a ledger fall is
    # the keys given for him: gates opened, household spared, occupied.
    if sg.get("player"):
        try:
            pid, _t = _player_and_titles(conn)
            if pid:
                _journal(conn, pid, "The walls are lost. The gates stand open "
                                    "and their banners hang from your tower; "
                                    "the household is spared, and the clerks "
                                    "are already counting.",
                         f"leaguer_fell_{war['id']}_{day_ord}")
        except Exception:
            pass
    if score >= SCORE_CAPITULATE:
        _make_peace(conn, dict(war, score=score, detail=json.dumps(det)),
                    "attacker", day_ord, events)


def _town_stage_fall(conn, war, det, sg, ha, day_ord, how, cas=0):
    """P11 (R12, D15; PLAN_D P4): the town wall is lost. The town falls (raid_burn.burn_for_town_fall: burnt from the
    edge, the burnt-out into the castle bailey, unrest once, a share of the county store carried off) and is recorded
    on the war; the survivors fall back - the castle's own men, less the fall-back losses, never more than held the
    town - and the castle stage begins on THIS day's clock with the castle's own barn (the town lived on its own
    stores). No score, no overlay, no fallen_day: the host stays besieging the fort. The burn is once-only (its
    record), so a replay that dies before the detail is written lands the same. The detail and the host row are
    plain statements (never a big string in a txn)."""
    from db import finance_engine as _fe, finance_military as _fm, manpower, raid_burn
    title = sg.get("target_title") or war["goal_title"]
    fort_id = sg.get("target_loc") or _county_fort(conn, title) or ""
    town_id = sg.get("town_loc") or ""
    pre = int(sg.get("garrison") or 0)
    fell = raid_burn.burn_for_town_fall(
        conn, war, town_id, _county_of(conn, fort_id) or "", day_ord, how,
        by=_strip(det.get("atk_name", "")), bailey=fort_id or None,
        to_county=manpower.county_of_title(conn, war["attacker_title"]) or "")
    base_c = min(int(sg.get("castle_garrison") or pre), pre)
    g = min(pre, max(min(GARRISON_MIN, pre),
                     int(round(base_c * (1.0 - TOWN_FALL_LOSS.get(how, 0.0))))))
    civ_m = _fort_civ_mouths(conn, fort_id)
    c_burn = max(1, int(round((g * 1.0 + civ_m * 0.5) * (1.0 - float(sg.get("stew_disc") or 0.0)))))
    supply, days_left = int(sg.get("castle_supply") or siege_supply_days("Count")), None
    try:
        from db import econ as _econ
        econ_st = _econ.load(conn)
        if econ_st.get("seeded_day") and fort_id in (econ_st.get("barns") or {}):
            bpd = _econ.barn_food_pd(econ_st, fort_id)
            supply = max(SIEGE_MIN_DAYS, min(SIEGE_MAX_DAYS, bpd // c_burn))
            days_left = bpd // c_burn
    except Exception as exc:
        print(f"[war] castle stage larder read skipped: {exc}")
    fstate = _fe._load_state(conn)
    supply += _fm.supply_bonus(fstate, title)
    if days_left is None:
        days_left = supply
    occ = det.setdefault("occupied_settlements", {})
    occ[town_id] = {"by": war["attacker_title"], "day": day_ord, "how": how, "fort": fort_id}
    for k in ("defied", "feast_done", "last_player_sortie", "gate_opened", "breached"):
        sg.pop(k, None)
    mp_c = _fort_moat_palisade(conn, fort_id)
    sg.update({"stage": "castle", "stage_loc": fort_id, "town_invest_day": int(sg["invest_day"]),
               "town_fallen_day": day_ord, "town_how": how, "town_garrison": pre,
               "invest_day": day_ord, "setback": 0, "garrison": g, "civ_mouths": civ_m,
               "moat": bool(mp_c["moat"]), "palisade": bool(mp_c["palisade"]),
               "wall_level": _effective_wall_level(conn, fstate, title, (_fm._book(fstate, title) or {}).get("walls", 0)),
               "supply": supply, "days_left": days_left, "ration_tier": "full",
               "def_morale": 75.0, "atk_morale": round(min(100.0, float(sg.get("atk_morale", 75.0)) + 8.0), 2),
               "last_drain_day": day_ord, "drained_days": 0, "last_event_day": day_ord})
    det["siege"] = sg
    det.pop("assault_pending", None)
    # P11 F5: the writes guard-last, so a crash anywhere replays to the same state: the burning and loot above
    # (idempotent), the event (idempotent on its id), the host row with its own town_fall_day mark (its banners
    # loss at most once), and the war's detail - the replay guard - LAST.
    _mint_event(conn, war, "war_town_fall", day_ord, _town_fall_text(det, sg, how, fell))
    hrow = _one(conn, "MATCH (h:HostNode {id: $id}) RETURN h.detail", {"id": ha["id"]})
    det_h = _det(hrow[0] if hrow else None)
    lose = cas if cas and int(det_h.get("town_fall_day") or 0) != int(day_ord) else 0
    det_h["town_fall_day"] = int(day_ord)
    conn.execute("MATCH (h:HostNode {id: $id}) SET h.garrison = $g, h.siege_supply = $s, h.detail = $hd"
                 + (", h.banners = h.banners - $c" if lose else ""),
                 {"id": ha["id"], "g": g, "s": supply, "hd": json.dumps(det_h), **({"c": lose} if lose else {})})
    conn.execute("MATCH (w:WarNode {id: $id}) SET w.detail = $d",
                 {"id": war["id"], "d": json.dumps(det)})
    try:
        from db import econ_war as _ew
        _ew.sync_siege_lines(conn)
    except Exception as exc:
        print(f"[war] siege_cut town_fall sync skipped: {exc}")
    _clear_siege_cache()
    return None


def _town_fall_text(det, sg, how, fell):
    return (f"The town wall of {_strip(sg.get('town_name') or 'the town')} is lost"
            + {"storm": " to a storm", "betrayal": " by treachery at a gate",
               "works": " to the works", "hunger": " to hunger"}.get(how, "")
            + ("; houses burn where they came in" if fell.get("burnt") else "")
            + "; its defenders have fallen back into "
            + _strip(sg.get("target_name") or det.get("goal_name", "the castle"))
            + ". The siege of the castle begins.")


def _outwork_fall(conn, war, det, sg, ha, day_ord, how, cas=0):
    """Realm Statecraft 1.4: a fort that is NOT the goal opens its gates.
    It is occupied for the war (the overlay every peace lifts) but the score
    rule stands: the +30 is the goal's alone. The siege blob is cleared so
    the host may sit down before another fort; the fall is remembered in
    detail['taken']. The edge and the host commit together (small rows);
    the war's detail is one statement after (never a big string inside a
    transaction that might roll back)."""
    target = sg["target_title"]
    occupier = war["attacker_title"]
    conn.execute("BEGIN TRANSACTION")
    try:
        conn.execute("MATCH (h:HostNode {id: $id}) SET h.state = 'camped'"
                     + (", h.banners = h.banners - $c" if cas else ""),
                     {"id": ha["id"], **({"c": cas} if cas else {})})
        if not _one(conn, "MATCH (g:TitleNode {id: $g})-[o:OCCUPIED_BY]->"
                          "(:TitleNode) WHERE o.war_id = $w RETURN o.since_day "
                          "ORDER BY o.since_day LIMIT 1",
                    {"g": target, "w": war["id"]}):
            conn.execute("MATCH (g:TitleNode {id: $g}), "
                         "(t:TitleNode {id: $t}) "
                         "CREATE (g)-[:OCCUPIED_BY {war_id: $w, "
                         "since_day: $d}]->(t)",
                         {"g": target, "t": occupier, "w": war["id"],
                          "d": day_ord})
        conn.execute("COMMIT")
    except Exception as exc:
        try:
            conn.execute("ROLLBACK")
        except Exception:
            pass
        print(f"[war] fall of {target} rolled back: {exc}")
        return
    taken = list(det.get("taken") or [])
    if target not in taken:
        taken.append(target)
    det["taken"] = taken
    det["siege"] = {}
    det.pop("assault_pending", None)
    conn.execute("MATCH (w:WarNode {id: $id}) SET w.detail = $d",
                 {"id": war["id"], "d": json.dumps(det)})
    _draw_siege_barn(conn, war["id"], sg, target, day_ord)
    try:
        from db import econ_war as _ew
        _ew.sync_siege_lines(conn)
    except Exception as exc:
        print(f"[war] siege_cut outwork sync skipped: {exc}")
    _clear_siege_cache()
    if sg.get("town_loc"):
        # P11 F1: the castle the town's burnt-out sheltered in has fallen; the war goes on, its bailey lets them go
        try:
            from db import raid_burn
            raid_burn.release_bailey(conn, sg["town_loc"], day_ord, only_war=war["id"])
        except Exception as exc:
            print(f"[war] bailey of {sg['town_loc']} not released: {exc}")
    name = _strip(sg.get("target_name") or target)
    _mint_event(conn, war, "war_fall_" + target, day_ord,
                f"{name} has opened its gates to the banners of "
                f"{_strip(det.get('atk_name', ''))}"
                + (" after a storm." if how == "storm" else
                   " by treachery at the gate." if how == "betrayal" else "."))


# ---------------------------------------------------------------------------
# M4: the stance provider — war closes borders. Consulted by travel_model
# .realm_stance via set_stance_provider; returns None to fall through.
# Realms here are KINGDOM location ids (title id minus the 'title_' prefix).
# ---------------------------------------------------------------------------

def stance(conn, traveler_realm, foreign_realm, season):
    try:
        liege = {a: b for a, b in _rows(
            conn, "MATCH (x:TitleNode)-[:DE_FACTO_VASSAL_OF]->(y:TitleNode) "
                  "RETURN x.id, y.id")}

        def kingdom_loc(tid):
            cur, seen = tid, set()
            while cur in liege and cur not in seen and len(seen) < 6:
                seen.add(cur)
                cur = liege[cur]
            loc = cur[6:] if cur.startswith("title_") else cur
            if _one(conn, "MATCH (k:LocationNode {id: $k}) "
                          "WHERE k.type = 'Kingdom' RETURN k.id", {"k": loc}):
                return loc
            # A king title whose id is not title_<kingdom_loc> (e.g. title_liege):
            # its CAPITAL_LOCATION is the Kingdom node itself (CONTAINS*1..5 skips 0 hops).
            row = _one(conn, "MATCH (t:TitleNode {id: $t})-[:CAPITAL_LOCATION]->"
                             "(k:LocationNode) WHERE k.type = 'Kingdom' "
                             "RETURN k.id ORDER BY k.id LIMIT 1", {"t": cur})
            if row:
                return row[0]
            # A liegeless count or duke: his "kingdom" is his own seat, which
            # never matches a travel border — use the kingdom his capital lies in.
            row = _one(conn, "MATCH (t:TitleNode {id: $t})-[:CAPITAL_LOCATION]->"
                             "(c:LocationNode)<-[:CONTAINS*1..5]-(k:LocationNode) "
                             "WHERE k.type = 'Kingdom' "
                             "RETURN k.id ORDER BY k.id LIMIT 1", {"t": cur})
            return row[0] if row else loc

        for w in active_wars(conn):
            if w["status"] != "raging":
                continue
            if _det(w["detail"]).get("private"):
                continue   # a vassal's war inside his realm closes no border
            ka = kingdom_loc(w["attacker_title"])
            kb = kingdom_loc(w["defender_title"])
            if ka == kb:
                continue
            if {traveler_realm, foreign_realm} == {ka, kb}:
                return "closed"
    except Exception:
        pass
    return None


def knight_battles_of(conn, cid, state=None):
    """Number of battles `cid` has ridden in and survived - on the SOUL
    (c.battles), never in war_state: the war ledger must hold only what an
    engagement's facts say (war_probe 'engagement leaves the ledger exactly
    as its facts would'). `state` is accepted for old call shapes, unused."""
    if conn is None or not cid:
        return 0
    row = _one(conn, "MATCH (c:Character {id: $c}) "
                     "RETURN coalesce(c.battles, 0)", {"c": cid})
    return int(row[0] or 0) if row else 0


def _stamp_knight_old_wound(conn, cid, war_id="", battle_key=""):
    """Stamp 'Old Wound' on `cid` (copying the war_field / war_leaguer shape)
    and apply the keyed -1 or -2 martial penalty AT this stamp site only via
    `skills.add_skill`. Derivation excludes 'Old Wound', so no double penalty;
    a knight who already carries 'Old Wound' is not penalised again."""
    if conn is None or not cid:
        return 0
    row = _one(conn, "MATCH (c:Character {id: $c}) "
                     "RETURN c.physical_traits", {"c": cid})
    traits = list(row[0] or []) if row else []
    if "Old Wound" in traits:
        return 0
    conn.execute("MATCH (c:Character {id: $c}) "
                 "SET c.physical_traits = $t",
                 {"c": cid, "t": traits + ["Old Wound"]})
    from db import skills as _skills
    delta = -2 if h01(f"knight_wound_sev|{war_id}|{battle_key}|{cid}") < 0.5 else -1
    _skills.add_skill(conn, cid, "martial", delta, "wound")
    return delta


def _knight_post_battle(conn, cid, war_id, battle_key, won, state=None):
    """Post-battle martial growth, wound roll, and lost-battle lance casualties
    for a surviving knight `cid` (Knights II K3/K7). Keyed on
    `(war_id, battle_key, cid)` via `h01` — never touches a shared RNG stream."""
    if conn is None or not cid:
        return {"gained": 0, "wounded": 0, "lance_lost": 0, "battles": 0}
    # The count and the last battle seen live on the SOUL (c.battles,
    # c.last_battle), never in war_state. A battle already applied to this
    # knight (crash-replay, or the engaged and passive paths meeting the same
    # battle) is a no-op - _battle_fates' idempotence holds for growth and
    # lance casualties too.
    bkey = f"{war_id}|{battle_key}"
    row = _one(conn, "MATCH (c:Character {id: $c}) RETURN "
                     "coalesce(c.battles, 0), coalesce(c.last_battle, '')",
               {"c": cid})
    prev = int(row[0] or 0) if row else 0
    if row and (row[1] or "") == bkey:
        return {"gained": 0, "wounded": 0, "lance_lost": 0, "battles": prev}
    conn.execute("MATCH (c:Character {id: $c}) "
                 "SET c.battles = $n, c.last_battle = $k",
                 {"c": cid, "n": prev + 1, "k": bkey})
    if prev <= 0:
        chance = KNIGHT_GROWTH_BLOODED_P
        why = "blooded"
    elif won:
        chance = KNIGHT_GROWTH_WON_P
        why = "battle"
    else:
        chance = KNIGHT_GROWTH_LOST_P
        why = "battle"
    gained = 0
    if h01(f"knight_battle_grow|{war_id}|{battle_key}|{cid}") < chance:
        from db import skills as _skills
        before = _skills.skill_of(conn, cid, "martial")
        after = _skills.add_skill(conn, cid, "martial", 1, why)
        gained = after - before
    wounded = 0
    if not won and h01(f"knight_battle_wound|{war_id}|{battle_key}|{cid}") < KNIGHT_OLD_WOUND_P:
        wounded = _stamp_knight_old_wound(conn, cid, war_id, battle_key)
    lance_lost = 0
    if not won:
        from db import knights as _kn
        cur_men = _kn.lance_men(conn, cid)
        roll_loss = int(h01(f"knight_battle_lance|{war_id}|{battle_key}|{cid}") * 3)
        lance_lost = min(cur_men, roll_loss)
        if lance_lost > 0:
            _kn.set_lance_men(conn, cid, cur_men - lance_lost, why="battle")
    return {"gained": gained, "wounded": wounded, "lance_lost": lance_lost, "battles": prev + 1}


def _battle_fates(conn, war, ha, hd, step, day_ord, events, rep=None, state=None):
    """One keyed roll per named soul per battle-week. Deaths go through
    death_engine.request_death (the tick's pending-drain lands them —
    funerals, widows, news all free); captures become PRISONER_OF edges,
    settled at the peace. Idempotent under crash-replay: same keys, same
    outcomes, check-before-create edges, dedup'd death queue.
    M6: the LOSER's commander (knight or non-player ruler-commander) is
    exposed on his own salted key (fate_cmd — reusing fate| would re-serve
    his ordinary roll; surviving commanders have a 25% sev-2 battle wound)
    and skipped in the knight loop that week; only the player commander is
    exempt here. Every rolled soul, spared included, is recorded into
    the report so the vignette's micro-events and the homecoming read the
    same truth. Rolls and iteration order are otherwise UNCHANGED."""
    at_min = day_ord * 1440 + 720
    loser, winner = (ha, hd) if step < 0 else (hd, ha)
    fates = []
    pid, _ = _player_and_titles(conn)

    def _mark(cid, kind, side, fate):
        if rep is not None:
            fates.append([cid, kind, side, fate])

    for host, is_loser in ((loser, True), (winner, False)):
        try:
            knights = json.loads(host["knights"] or "[]")
            levy = json.loads(host["levy"] or "[]")
        except Exception:
            continue
        keep_k, keep_l = list(knights), list(levy)
        side = host.get("side") or ("attacker" if host is ha else "defender")
        cmd = host.get("commander_cid") or ""
        cmd_cleared = False
        if is_loser and cmd and cmd in knights:
            r = h01(f"fate_cmd|{war['id']}|{day_ord}|{cmd}")
            if r < FATE_CMD_DEAD:
                de.request_death(conn, cmd, "war", at_min)
                keep_k.remove(cmd)
                _mark(cmd, "commander", side, "dead")
            elif r < FATE_CMD_DEAD + FATE_CMD_CAPTURED:
                _capture(conn, cmd, war, winner["owner_title"], day_ord)
                keep_k.remove(cmd)
                _mark(cmd, "commander", side, "captured")
            else:
                _mark(cmd, "commander", side, "spared")
        elif is_loser and cmd and cmd not in knights and cmd != pid:
            r = h01(f"fate_cmd|{war['id']}|{day_ord}|{cmd}")
            if r < FATE_CMD_DEAD:
                de.request_death(conn, cmd, "war", at_min)
                host["commander_cid"] = ""
                cmd_cleared = True
                _mark(cmd, "commander", side, "dead")
            elif r < FATE_CMD_DEAD + FATE_CMD_CAPTURED:
                _capture(conn, cmd, war, winner["owner_title"], day_ord)
                host["commander_cid"] = ""
                cmd_cleared = True
                _mark(cmd, "commander", side, "captured")
            else:
                _mark(cmd, "commander", side, "spared")
                if r < FATE_CMD_DEAD + FATE_CMD_CAPTURED + 0.25:
                    from db import conditions as _cond_bf
                    _cond_bf.add(conn, cmd, "wound", 2, at_min,
                                 source="battle", hp_cost=0)
        for cid in knights:
            if is_loser and cid == cmd:
                continue   # his commander's fate rolled above — one jeopardy
            r = h01(f"fate|{war['id']}|{day_ord}|{cid}")
            if is_loser and r < FATE_KNIGHT_DEAD:
                de.request_death(conn, cid, "war", at_min)
                keep_k.remove(cid)
                _mark(cid, "knight", side, "dead")
            elif is_loser and r < FATE_KNIGHT_DEAD + FATE_KNIGHT_CAPTURED:
                _capture(conn, cid, war, winner["owner_title"], day_ord)
                keep_k.remove(cid)
                _mark(cid, "knight", side, "captured")
            elif not is_loser and r < FATE_WINNER_DEAD:
                de.request_death(conn, cid, "war", at_min)
                keep_k.remove(cid)
                _mark(cid, "knight", side, "dead")
            else:
                _mark(cid, "knight", side, "spared")
        for cid in levy:
            r = h01(f"fate|{war['id']}|{day_ord}|{cid}")
            if r < (FATE_LEVY_DEAD if is_loser else FATE_WINNER_DEAD):
                de.request_death(conn, cid, "war", at_min)
                keep_l.remove(cid)
                _mark(cid, "levy", side, "dead")
            else:
                _mark(cid, "levy", side, "spared")
        if keep_k != knights or keep_l != levy or cmd_cleared:
            conn.execute("MATCH (h:HostNode {id: $id}) SET h.knights = $k, "
                         "h.levy = $l, h.commander_cid = $cmd",
                         {"id": host["id"], "k": json.dumps(keep_k),
                          "l": json.dumps(keep_l),
                          "cmd": host.get("commander_cid") or ""})
        for cid in keep_k:
            # Knights II K7: growth/wound for each surviving knight - on the
            # soul, keyed, idempotent per battle (see _knight_post_battle).
            _knight_post_battle(conn, cid, war["id"], day_ord,
                                won=not is_loser)

    if rep is not None:
        # One batch name fetch — the report speaks in names, never ids.
        ids = sorted({f[0] for f in fates})
        names = {r[0]: r[1] for r in _rows(
            conn, "MATCH (c:Character) WHERE c.id IN $ids "
                  "RETURN c.id, c.name", {"ids": ids})} if ids else {}
        rep["fates"] = [[cid, names.get(cid, ""), kind, side, fate]
                        for cid, kind, side, fate in fates]


def _capture(conn, cid, war, captor_top, day_ord):
    """A soul taken on the field. dungeon.capture is the ONE door for every
    PRISONER_OF write (D3), idempotent. M9's hostage-as-guest stands for an
    AI captor: he RESIDES at the captor's seat (the lazy fort-node housing
    shape); at the PLAYER's materialised keep he goes to a cell (D2)."""
    from db import dungeon
    dungeon.capture(conn, cid, captor_top, day_ord, "war", war_id=war["id"])


def _drift_score(conn, war, day_ord):
    det = _det(war["detail"])
    if int(det.get("last_drift_day") or 0) >= day_ord:
        return
    det["last_drift_day"] = day_ord
    s = int(war["score"])
    if s != 0:
        s += -1 if s > 0 else 1
    conn.execute("MATCH (w:WarNode {id: $id}) SET w.score = $s, w.detail = $det",
                 {"id": war["id"], "s": s, "det": json.dumps(det)})


# ---------------------------------------------------------------------------
# Peace — one transaction; term ops are an interpreter over the catalog.
# ---------------------------------------------------------------------------

def _make_peace(conn, war, outcome, day_ord, events, terms=None):
    """`terms` (priced peace, OPEN_ITEMS seam): None applies the cause's full
    terms for `outcome`; a basket (a list of peace_terms ids, [] for white)
    applies exactly that basket instead. Truces, demobilization, occupation
    lifts and the news are unchanged either way."""
    if war.get("status") == "ended":
        return
    cb = war_catalog.get(war["cb"])
    det = _det(war["detail"])
    applied = []
    losses = []   # (title, dead) — the people are told after the commit
    company_men_now = _company_men_by_title(conn)   # read before the txn
    realm_owners = {
        r[0] for r in _rows(
            conn, "MATCH (t:TitleNode) WHERE t.tier IN ['Duke', 'King', 'Emperor'] "
                  "RETURN t.id")
    }
    pid_pre, ptids_pre = _player_and_titles(conn)
    p_pre = None
    if pid_pre and ptids_pre:
        pr = _one(conn, "MATCH (c:Character {id: $c}) RETURN coalesce(c.name, ''), coalesce(c.dynasty, ''), coalesce(c.is_noble, false)", {"c": pid_pre})
        from db import houses as _h_p
        phouse = _h_p.house_of_row(pr[1], pr[0], bool(pr[2]), True) if pr else ""
        tn = [r[0] for r in _rows(conn, "MATCH (t:TitleNode) WHERE t.id IN $ids RETURN coalesce(t.name, t.id) ORDER BY t.id", {"ids": ptids_pre})]
        try: import player_api as _pa_p; prim_pre = _pa_p.primary_seat(conn, pid_pre)[0] or ""
        except Exception: prim_pre = ptids_pre[0]
        p_pre = {"name": (pr[0] if pr else "") or "the lord", "house": phouse or "", "primary": prim_pre, "names": tn}
    conn.execute("BEGIN TRANSACTION")
    try:
        # The Kuzu txn lesson (death epic): a failed statement auto-rolls the
        # transaction back — NEVER swallow inside it, or later statements
        # auto-commit individually and a partial peace lands. Term ops guard
        # their own reads and return None rather than fail; a hard error here
        # aborts the whole peace and the campaign retries it next week.
        if terms is not None:
            from db import peace_terms
            applied.extend(peace_terms.apply(conn, war, outcome, terms, day_ord))
        else:
            ops = cb["terms"][outcome]
            # R1: a raid ends as a raid - its riders carry off what they can
            # (raid_loot) - unless the lord's sealed letter named his terms.
            if det.get("raid") and not det.get("ultimatum_yielded") and cb.get("raid_terms"):
                ops = cb["raid_terms"][outcome]
            for op in ops:
                res = _apply_term(conn, war, outcome, op, day_ord)
                if res:
                    applied.append(res)
        # Demobilize (M2a): survivors ride home pro-rata to their senders;
        # the rounding remainder is the dead of the march.
        for side, host in sorted(_hosts_of(conn, war["id"]).items()):
            if host["state"] == "disbanded":
                continue
            try:
                con = json.loads(host["contributions"] or "{}")
            except Exception:
                con = {}
            total = sum(con.values()) or 1
            survivors = max(0, int(host["banners"]))
            # Military options: the companies that still stand are the
            # marshal's book's men, not levy — they do not ride home as
            # banners restored to a title. (R1: no company rides a raid;
            # Duke/King/Emperor musters already zeroed `companies`, so their
            # companies are inside `contributions`, not added on top.)
            if not det.get("raid") and host["owner_title"] not in realm_owners:
                survivors = max(0, survivors - int(
                    (company_men_now or {}).get(host["owner_title"]) or 0))
            for t, c in sorted(con.items()):
                back = int(survivors * c / total)
                # Not every banner the host lost is a dead man: the wounded, the
                # taken-and-freed and the men who slipped away walk home at the
                # peace with the survivors; FALLEN_DEAD_SHARE of the fallen are
                # dead (economy 10-28: with every loss booked as a death one
                # kingdom war cost ~5% of the realm, ten years of F5 growth)
                fallen = max(0, int(c) - back)
                back += fallen - int(round(fallen * FALLEN_DEAD_SHARE))
                if back > 0:
                    conn.execute("MATCH (t:TitleNode {id: $t}) "
                                 "SET t.military_strength = "
                                 "t.military_strength + $b",
                                 {"t": t, "b": back})
                if int(c) - back > 0:
                    losses.append((t, int(c) - back))
            conn.execute("MATCH (h:HostNode {id: $id}) "
                         "SET h.state = 'disbanded'", {"id": host["id"]})
        # M7: occupations are war overlays — every peace lifts this war's,
        # whatever the outcome (a won goal changes hands by TERM ops, not
        # by the overlay lingering).
        conn.execute("MATCH (:TitleNode)-[o:OCCUPIED_BY]->(:TitleNode) "
                     "WHERE o.war_id = $w DELETE o", {"w": war["id"]})
        _mint_truce(conn, war, day_ord, cb["truce_days"])
        # Title-transfer descriptors ride the term results out of the
        # transaction (Past as Deeds D3, R5): pulled off here so the stored
        # war detail stays as it always was, minted after the COMMIT below.
        title_deeds = [op["_deed"] for op in applied
                       if isinstance(op, dict) and op.get("_deed")]
        for op in applied:      # W2/W4: a term may carry several transfers
            if isinstance(op, dict):
                title_deeds.extend(op.pop("_deeds", None) or [])
        ransom_pay = []     # (cid, payer, captor, amt, liege) - paid after the commit
        loot = []           # R1: raid_loot descriptors - moved after the commit
        for op in applied:
            if isinstance(op, dict):
                op.pop("_deed", None)
                ransom_pay.extend(op.pop("_pay", None) or [])
                if op.get("_loot"):
                    loot.append(op.pop("_loot"))
        det["applied"] = applied
        det.pop("occupied_settlements", None)   # P11 F1: peace frees the towns this war took
        conn.execute(
            "MATCH (w:WarNode {id: $id}) SET w.status = 'ended', "
            "w.outcome = $o, w.ended_day = $d, w.detail = $det",
            {"id": war["id"], "o": outcome, "d": day_ord,
             "det": json.dumps(det)})
        conn.execute("COMMIT")
    except Exception as exc:
        try:
            conn.execute("ROLLBACK")
        except Exception:
            pass
        print(f"[war] peace for {war['id']} rolled back: {exc}")
        return

    # Post-commit: sync peace gold_pct reparations into statecraft_books book balance
    # (prevents false-positive chest shortfall after lawful war reparations).
    try:
        from db import knights as _kn_sb, statecraft_books as _sb_war
        for op in applied:
            if isinstance(op, dict) and op.get("op") == "gold_pct" and int(op.get("amount") or 0) > 0:
                amt = int(op["amount"])
                frm, to = str(op.get("from") or ""), str(op.get("to") or "")
                if frm and _kn_sb.is_player_title(conn, frm):
                    _sb_war.record_known_delta(conn, frm, -amt, day_ord=day_ord,
                                               pre_actual_d=_sb_war.actual_title_gold(conn, frm) + amt)
                if to and _kn_sb.is_player_title(conn, to):
                    _sb_war.record_known_delta(conn, to, amt, day_ord=day_ord,
                                               pre_actual_d=max(0, _sb_war.actual_title_gold(conn, to) - amt))
    except Exception as exc:
        print(f"[war] statecraft book reparations sync skipped for {war['id']}: {exc}")

    # Post-commit (R1): the raiders' loot rides home - the folk's coin and the
    # county's grain MOVED (purse / econ store), never minted. Recorded on the
    # war for the chronicle.
    for lt in loot:
        try:
            got = _carry_loot(conn, war, lt, day_ord)
            det["loot"] = got
            conn.execute("MATCH (w:WarNode {id: $id}) SET w.detail = $d",
                         {"id": war["id"], "d": json.dumps(det)})
        except Exception as exc:
            print(f"[war] raid loot for {war['id']} skipped: {exc}")
    # P9 / P11 F1: the war is over - the burnt-out who fled to the castle's bailey go on, a raid's or a town fall's
    # (raid_burn.raid_over; a no-op for a war that burnt nothing; never raises)
    from db import raid_burn
    raid_burn.raid_over(conn, war["id"], day_ord)
    try:
        from db import econ_war as _ew
        _ew.sync_siege_lines(conn)
    except Exception as exc:
        print(f"[war] siege_cut peace sync skipped: {exc}")
    _clear_siege_cache()
    # Post-commit: the treaty ransoms change hands through the one coin door
    # (payer title -> captor title, a third of it on to the captor's liege).
    for rcid, rpayer, rcaptor, ramt, rliege in ransom_pay:
        try:
            from db import purse as _purse_rs
            got = _purse_rs.transfer(
                conn, (_purse_rs.TITLE, rpayer), (_purse_rs.TITLE, rcaptor),
                ramt, "treaty_ransom", partial=True)
            if got > 0 and rliege and got // 3 > 0:
                _purse_rs.transfer(
                    conn, (_purse_rs.TITLE, rcaptor), (_purse_rs.TITLE, rliege),
                    got // 3, "crown_share", partial=True)
            if got > 0:
                from db import life_deeds as _ld_rs
                from db import dungeon as _dg_rs
                _ld_rs.ransom_paid(conn, _dg_rs.ruler_of_title(conn, rpayer),
                                   rcid, got, day_ord)
        except Exception as exc:
            print(f"[war] treaty ransom for {rcid} skipped: {exc}")
    # Post-commit (Past as Deeds D3, R5): a title that changed hands in this
    # peace is a deed. deeds.record is forbidden inside the transaction above.
    for desc in title_deeds:
        try:
            from db import life_deeds
            life_deeds.title_transfer(conn, desc)
        except Exception as exc:
            print(f"[war] title deed skipped: {exc}")
        from db import titles as _titles_t
        _titles_t.on_transferred(conn, desc)    # a lord left landless keeps no council
    if p_pre and any((d or {}).get("from_cid") == pid_pre for d in title_deeds):
        rem = sorted(_rows(conn, "MATCH (c:Character {id: $c})-[:HOLDS_TITLE]->(t:TitleNode) RETURN t.id, t.tier ORDER BY t.id", {"c": pid_pre}), key=lambda r: (-de.TIER_ORDER.get(r[1] or "", 0), r[0]))
        try:
            if not rem:
                from db import heir as _heir_dep
                fn = getattr(_heir_dep, "on_player_deposed", None)
                if callable(fn):
                    wcid = next(((d or {}).get("to_cid") for d in title_deeds if (d or {}).get("from_cid") == pid_pre and (d or {}).get("to_cid")), "")
                    fn(conn, pid_pre, p_pre["name"], p_pre["house"], {"cid": wcid} if wcid else None, int(day_ord), title_names=p_pre["names"], allow_claimant=False)
            elif p_pre["primary"] and p_pre["primary"] not in {r[0] for r in rem}:
                from db import risings as _ris_rel
                fn = getattr(_ris_rel, "relocate_player_seat", None)
                if callable(fn): fn(conn, pid_pre, next((r[0] for r in rem if r[1] == "Count"), rem[0][0]), int(day_ord))
        except Exception as exc: print(f"[war] player title-loss hook skipped: {exc}")
    # CONVERSION V1: a realm converted by the peace has no faith policy left to follow (post-commit:
    # the record is a JSON write, never inside the peace's transaction).
    for op in applied:
        if isinstance(op, dict) and op.get("op") == "convert_state_religion":
            try:
                from db import faith_policy
                faith_policy.reset(conn, op.get("title") or "")
            except Exception as exc:
                print(f"[war] faith policy reset skipped: {exc}")
    # Deed reactions: a realm brought under a liege by the peace is an oath
    # of fealty from its ruler to the victor's ruler (post-commit).
    for op in applied:
        if isinstance(op, dict) and op.get("op") == "transfer_de_facto":
            try:
                from db import alliances, life_deeds
                vassal = alliances.ruler_of(conn, op.get("title") or "")
                lord = alliances.ruler_of(conn, op.get("to") or "")
                if vassal and lord:
                    life_deeds.oath_of_fealty(
                        conn, vassal, lord, day_ord * 1440 + 10 * 60)
            except Exception as exc:
                print(f"[war] fealty deed skipped: {exc}")
    # Post-commit: the dead leave the people (military options) — only the
    # dead; the survivors' banners were restored inside the peace itself.
    if losses:
        try:
            from db import manpower
            mst = manpower.load_state(conn)
            dead_rows = []
            for t, dead in losses:
                try:
                    # R3: a realm title's dead are the county people only in
                    # the folk part of its household, and none at all when its
                    # ruler holds the seat Count title (that title's own loss
                    # drains the seat's levy, once).
                    n, tier, cid = _people_dead_of(conn, mst, t, dead,
                                                   company_men_now)
                    gone = manpower.record_losses(conn, mst, t, n) if n > 0 else 0
                    # R4: the war's dead, exact, for the balance sim.
                    dead_rows.append({"day": int(day_ord), "war": war["id"],
                                      "cb": war.get("cb") or "",
                                      "raid": bool(det.get("raid")),
                                      "title": t, "tier": tier,
                                      "county": cid or "", "banners": int(dead),
                                      "n": int(gone or 0)})
                except Exception as exc:
                    print(f"[war] losses for {t} not recorded: {exc}")
            manpower.save_state(conn, mst)
            _log_war_dead(conn, dead_rows, day_ord)
        except Exception as exc:
            print(f"[war] losses not recorded: {exc}")
    # Knights II K3: knight banners stay out of HostNode.contributions and are
    # summed live over knights not away in a host. After hosts disband at peace,
    # re-sync the player's top title facade so returning knights' current live
    # lance banners land immediately with zero drift.
    try:
        from db import manpower
        p_top, _p_cids, _ = manpower._player_top_knight_cids(conn)
        if p_top:
            mst = manpower.load_state(conn)
            if mst.get("counties"):
                manpower.sync_strength(
                    conn, mst, p_top,
                    company_men=int((company_men_now or {}).get(p_top) or 0),
                )
    except Exception as exc:
        print(f"[war] post-peace player strength sync skipped: {exc}")
    # Post-commit: fervor settles, the reserved slot clears, the news rides.
    sg_peace = det.get("siege") or {}
    if sg_peace.get("invest_day") and not sg_peace.get("fallen_day"):
        _draw_siege_barn(conn, war["id"], sg_peace,
                         sg_peace.get("target_title") or war.get("goal_title"),
                         day_ord)
    if war.get("holy"):
        _settle_holy(conn, war, outcome, day_ord)
    _clear_holy_slot(conn, war["id"])
    # M9: the freed guest-hostages ride for their own seats — residency
    # moves stay OUTSIDE the peace transaction by doctrine.
    for op in applied:
        if op.get("op") == "release_prisoners":
            from db import dungeon as _dg_peace
            for cid in op.get("cids") or []:
                try:
                    _dg_peace.release(conn, cid, "peace", day_ord)
                except Exception as exc:
                    print(f"[war] release of {cid} skipped: {exc}")
    if not any(isinstance(op, dict) and op.get("op") == "release_prisoners" for op in applied):
        try:
            from db import dungeon as _dg_peace
            _dg_peace.on_priced_peace_leftovers(conn, war["id"], day_ord)
        except Exception as exc:
            print(f"[war] priced peace leftovers for {war['id']} skipped: {exc}")
    # OI-3039: defeated independence rebel stands hostage at liege's seat (AFTER release_prisoners).
    for op in applied:
        if isinstance(op, dict) and op.get("op") == "rebel_hostage":
            try:
                _apply_rebel_hostage(conn, war, op, day_ord)
            except Exception as exc:
                print(f"[war] rebel hostage for {war['id']} skipped: {exc}")
    # Met by station: a peace that moved a title or freed a realm may have
    # given the lord a new liege or vassal ruler (post-commit, idempotent).
    if any(op.get("op") in ("transfer_title", "transfer_de_facto",
                            "depose_to_heir", "independence")
           for op in applied):
        try:
            from db import station_meetings
            station_meetings.run(conn)
        except Exception as exc:
            print(f"[war] met-by-station skipped: {exc}")
    _mint_event(conn, war, "war_peace", day_ord, _peace_line(det, outcome))
    # Realm Statecraft 3.2 (Argon F9): the calls still riding or unanswered
    # are void with the war (post-commit; alliance_state is its own store).
    try:
        from db import alliances
        alliances.on_war_end(conn, war["id"], day_ord)
    except Exception as exc:
        print(f"[war] calls not voided for {war['id']}: {exc}")
    # M5: if the player's banners served, the marshal reads the names.
    summ = det.get("summons") or {}
    if summ.get("answer") in ("answer_call", "send_banners"):
        _will_war_thread(conn, "homecoming_thread", day_ord)


def _apply_rebel_hostage(conn, war, op, day_ord):
    """OI-3039: dock liege opinion (-40) and hold defeated rebel 90 days."""
    import inspect
    from db import dungeon as _dg_h
    atk_t, def_t = op.get("attacker") or "", op.get("defender") or ""
    q = f"MATCH (c:Character)-[:HOLDS_TITLE]->(t:TitleNode {{id: $t}}) WHERE {de.alive('c')} RETURN c.id ORDER BY c.id LIMIT 1"
    rebel, liege = (_one(conn, q, {"t": atk_t}) or [""])[0] if atk_t else "", (_one(conn, q, {"t": def_t}) or [""])[0] if def_t else ""
    if not rebel or not def_t: return
    if liege and liege != rebel: _bump_opinion(conn, liege, rebel, int(op.get("opinion") or -40))
    days_h, until = int(op.get("days") or 90), int(day_ord) + int(op.get("days") or 90)
    if rebel == _player_and_titles(conn)[0]:
        from db import war_field as _wf_h
        own_st = _PASS_STATE.get("state") is None; st_w = _load_state(conn) if own_st else _PASS_STATE["state"]
        sig = inspect.signature(_wf_h._captivity_begin).parameters
        kw = {"captor": def_t, "line": "Your rising has failed. By the terms of peace you stand hostage at your liege's seat for ninety days."}
        if "days" in sig: kw["days"] = days_h
        if "cause" in sig: kw["cause"] = "hostage"
        _wf_h._captivity_begin(conn, war, int(day_ord), st_w, **kw)
        if isinstance(st_w.get("captivity"), dict): st_w["captivity"].update(war_id="", until_day=until, cause="hostage")
        if own_st: _save_state(conn, st_w)
    else:
        sig = inspect.signature(_dg_h.capture).parameters
        _dg_h.capture(conn, rebel, def_t, int(day_ord), "hostage", war_id="", **({"until_day": until} if "until_day" in sig else {}))
    if (_dg_h.edge_of(conn, rebel) or (None,))[0] == def_t:
        conn.execute("MATCH (:Character {id: $c})-[p:PRISONER_OF]->(:TitleNode {id: $t}) WHERE p.war_id <> '' SET p.war_id = ''",
                     {"c": rebel, "t": def_t})
        dst = _dg_h.load_state(conn)
        rec = (dst.get("p") or {}).get(rebel)
        if isinstance(rec, dict):
            for _ik in ("ransom", "price_inst"):
                if rec.get(_ik):
                    _dg_h._void_instrument(conn, rec[_ik], "hostage")
                    rec[_ik] = ""
            rec.update(cause="hostage", until_day=until, war="")
            _dg_h.save_state(conn, dst)


def _peace_line(det, outcome):
    a = det.get("atk_name", "the attacker")
    b = det.get("def_name", "the defender")
    if det.get("raid"):
        g = _strip(det.get("goal_name", "the border country"))
        if outcome == "attacker":
            return (f"The riders of {a} are home from {g} with cattle and "
                    f"plunder.")
        if outcome == "defender":
            return f"The riders of {a} were driven out of {g}; {b} held."
        return f"The riders of {a} have gone home from {g}, and little gained."
    if outcome == "attacker":
        return (f"The war between {a} and {b} is done; {a} has what it "
                f"came for.")
    if outcome == "defender":
        return f"The war between {a} and {b} is done; {b} held."
    return (f"The war between {a} and {b} has guttered out; both sides "
            f"call it honor and go home.")


WAR_DEAD_LOG_DAYS = 730            # R4: the log keeps two years of the war's dead


def _people_dead_of(conn, mst, title_id, dead, company_men_now=None):
    """(people dead, tier, county) for `dead` banners a title lost (R3).
    A Count title: all of them, from its county. A realm title (Duke, King,
    Emperor - manpower.REALM_TIERS) drains its SEAT county: nothing when its
    ruler also holds that seat's Count title (the Count title's own loss
    already drains the seat's levy, which is where those men came from: the
    s15 r5 double drain, ~10% of the war dead); otherwise only the folk part
    of its household (folk / (knights + companies + folk)) - knight banners
    are a quota and hired companies are no county's people (the player's
    realm titles carry no knight banners in a host's contributions)."""
    from db import manpower
    trow = _one(conn, "MATCH (t:TitleNode {id: $t}) RETURN t.tier", {"t": title_id})
    tier = (trow[0] if trow else "") or ""
    cid = manpower.county_of_title(conn, title_id)
    dead = max(0, int(dead))
    if tier not in manpower.REALM_TIERS or not cid:
        return dead, tier, cid

    def _holder(tid):
        r = _one(conn, "MATCH (c:Character)-[:HOLDS_TITLE]->(t:TitleNode {id: $t}) "
                       f"WHERE {de.alive('c')} RETURN c.id ORDER BY c.id", {"t": tid})
        return r[0] if r else None
    seat_t = manpower.title_of_county(conn, cid)
    h_realm = _holder(title_id)
    if h_realm and seat_t and _holder(seat_t) == h_realm:
        return 0, tier, cid
    folk = int(manpower.adults_of(manpower.ensure_people(conn, mst, cid))
               * manpower.HOUSEHOLD_PEOPLE_SHARE)
    _pid, ptitles = _player_and_titles(conn)
    if title_id in (ptitles or ()):
        k = 0
    else:
        try:
            from db import finance_military as _fm
            k = int(_fm.base_retinue_cap(tier)) * manpower.HOUSEHOLD_KNIGHT_BANNERS
        except Exception:
            k = 0
    tr = int(manpower.tier_retinue_banners(conn, title_id, tier) or 0)
    comp = int((company_men_now or {}).get(title_id) or 0)
    return int(round(dead * folk / max(1, k + tr + comp + folk))), tier, cid


# R4: the war state daily_pass holds in memory while it runs (it saves it at
# the end): a log written by a peace inside the pass goes into THAT dict, or
# the pass's own save would overwrite it. Outside a pass, load and save.
_PASS_STATE = {"state": None}


def _log_war_dead(conn, rows, day_ord):
    """Append the peace's dead to war_state["war_dead_log"] (R4: balance_sim
    reads it into events.jsonl), keeping WAR_DEAD_LOG_DAYS of entries."""
    if not rows:
        return
    st = _PASS_STATE.get("state")
    own = st is None
    if own:
        st = _load_state(conn)
    log = [e for e in (st.get("war_dead_log") or [])
           if int(e.get("day") or 0) > int(day_ord) - WAR_DEAD_LOG_DAYS]
    log.extend(rows)
    st["war_dead_log"] = log
    if own:
        _save_state(conn, st)


def _carry_loot(conn, war, lt, day_ord):
    """R1, post-commit: the raiders carry home what they can carry -
    RAID_CARRY_D pence and RAID_CARRY_SACKS grain sacks a surviving rider -
    from the raided county: the coin from its folk's purse into the winner's
    chest (purse.transfer, partial: what the folk have), the grain from the
    county's store into the winner's seat county's store. A move, never a
    mint. A world whose economy keeps no such county (unseeded) has no folk
    purse: the coin then comes from the raided lord's chest, partial."""
    from db import econ, purse, manpower
    riders = max(0, int(lt.get("riders") or 0))
    county, to, from_top = lt.get("county") or "", lt.get("to") or "", lt.get("from_top") or ""
    out = {"coin": 0, "grain": 0.0, "riders": riders}
    if riders <= 0 or not to:
        return out
    key = f"raid_loot|{war['id']}"
    st = econ.load(conn)
    counties = st.get("counties") or {}
    if county and county in counties:
        out["coin"] = purse.transfer(
            conn, (purse.FOLK, county), (purse.TITLE, to), riders * RAID_CARRY_D,
            "raid_loot", partial=True, key=key, day_ord=day_ord, econ_st=st)
        dest = manpower.county_of_title(conn, to)
        if dest and dest != county and dest in counties:
            taken = econ.take(st, county, "grain_sack", riders * RAID_CARRY_SACKS)
            if taken > 0:
                econ.give(st, dest, "grain_sack", taken)
            out["grain"] = taken
        econ.save(conn, st)
    elif from_top:
        out["coin"] = purse.transfer(
            conn, (purse.TITLE, from_top), (purse.TITLE, to), riders * RAID_CARRY_D,
            "raid_loot", partial=True, key=key, day_ord=day_ord)
    return out


def _apply_term(conn, war, outcome, op, day_ord):
    kind = op["op"]
    atk, dfd = war["attacker_title"], war["defender_title"]
    winner = atk if outcome == "attacker" else dfd
    if kind == "gold_pct":
        loser = dfd if op["loser"] == "defender" else atk
        gainer = atk if loser == dfd else dfd
        row = _one(conn, "MATCH (t:TitleNode {id: $t}) "
                         "RETURN coalesce(t.gold, 0), t.tier", {"t": loser})
        if not row:
            return None
        cap = op.get("cap_x", 200) * de.TIER_ORDER.get(row[1], 1)
        amt = min(int(int(row[0]) * op["pct"]), cap)
        if amt <= 0:
            return None
        conn.execute("MATCH (t:TitleNode {id: $t}) SET t.gold = t.gold - $a",
                     {"t": loser, "a": amt})
        conn.execute("MATCH (t:TitleNode {id: $t}) SET t.gold = t.gold + $a",
                     {"t": gainer, "a": amt})
        return {"op": kind, "from": loser, "to": gainer, "amount": amt}

    if kind == "raid_loot":
        # R1: reads only - the move is made after the peace commits
        # (_carry_loot): an econ state rewrite never sits inside a txn.
        loser = dfd if outcome == "attacker" else atk
        crow = _one(conn, "MATCH (t:TitleNode {id: $t})-[:CAPITAL_LOCATION]->"
                          "(l:LocationNode) WHERE l.type = 'County' RETURN l.id",
                    {"t": war["goal_title"]})
        hrow = _one(conn, "MATCH (h:HostNode) WHERE h.war_id = $w AND "
                          "h.side = $s AND h.state <> 'disbanded' "
                          "RETURN h.banners ORDER BY h.id",
                    {"w": war["id"], "s": outcome})
        riders = int(hrow[0]) if hrow and hrow[0] else 0
        if riders <= 0:
            return None
        spec = {"county": crow[0] if crow else "", "to": winner,
                "from_top": loser, "riders": riders}
        return {"op": kind, "county": spec["county"], "to": winner,
                "riders": riders, "_loot": spec}

    if kind == "transfer_de_facto":
        goal = war["goal_title"]
        if goal == winner:
            return None
        # world-titles A10 (2): a Count goal whose de-jure Duke title already
        # sits inside the winner's de facto realm is wired under THAT duke,
        # not straight under the winner (a king): the chain stays
        # county -> duchy -> kingdom.
        liege_to = winner
        grow = _one(conn, "MATCH (t:TitleNode {id: $g})-[:DE_JURE_VASSAL_OF]->"
                          "(d:TitleNode) WHERE t.tier = 'Count' "
                          "RETURN d.id, d.tier", {"g": goal})
        if grow and grow[1] == "Duke" and grow[0] != winner:
            cur, seen = grow[0], set()
            while cur and cur != winner and cur not in seen and len(seen) < 6:
                seen.add(cur)
                up = _one(conn, "MATCH (a:TitleNode {id: $a})-"
                                "[:DE_FACTO_VASSAL_OF]->(b:TitleNode) "
                                "RETURN b.id", {"a": cur})
                cur = up[0] if up else None
            if cur == winner:
                liege_to = grow[0]
        # world-titles A10 (1): the goal is a sub-title the loser's own ruler
        # holds (his demesne county/duchy, not his top): the winner's ruler
        # takes the HOLDS_TITLE too, through the one transfer door (its deed
        # is minted post-commit by _make_peace, like transfer_title's).
        loser_top = dfd if outcome == "attacker" else atk
        take = None
        carried = []        # W4: the goal's demesne children go with it
        if goal != loser_top:
            def _holder(t):
                return _one(conn, "MATCH (c:Character)-[:HOLDS_TITLE]->"
                                  "(t:TitleNode {id: $t}) "
                                  f"WHERE {de.alive('c')} RETURN c.id ORDER BY c.id",
                            {"t": t})
            gh, wh = _holder(goal), _holder(winner)
            if gh and wh and wh[0] != gh[0]:
                # S = the goal plus every title under it (de facto) that the
                # goal's own holder holds (a king's seat duchy goes WITH its
                # seat county). One man never holds titles in two realms, so
                # if the goal's holder keeps ANY title outside S (the loser's
                # top, a vassal duke's duchy) all of S passes to the winner's
                # ruler; a holder who owns only S keeps it and just kneels.
                s_set, frontier = [goal], [goal]
                while frontier and len(s_set) < 12:
                    nxt = []
                    for up in frontier:
                        for (kid,) in _rows(
                                conn, "MATCH (k:TitleNode)-[:DE_FACTO_VASSAL_OF]->"
                                      "(u:TitleNode {id: $u}) RETURN k.id "
                                      "ORDER BY k.id", {"u": up}):
                            kh = _holder(kid)
                            if kid not in s_set and kh and kh[0] == gh[0]:
                                s_set.append(kid)
                                nxt.append(kid)
                    frontier = nxt
                held_all = [r[0] for r in _rows(
                    conn, "MATCH (c:Character {id: $c})-[:HOLDS_TITLE]->"
                          "(t:TitleNode) RETURN t.id ORDER BY t.id", {"c": gh[0]})]
                if any(t not in s_set for t in held_all):
                    take = wh[0]
                    carried = s_set[1:]
        # A county the winner's ruler takes in person is his demesne: it never
        # answers to a duke he does not hold himself (a king's own county under
        # his vassal paid that vassal tribute - the v1 review's blocker).
        if take and liege_to != winner:
            lt = _one(conn, "MATCH (c:Character)-[:HOLDS_TITLE]->"
                            "(t:TitleNode {id: $t}) "
                            f"WHERE {de.alive('c')} RETURN c.id ORDER BY c.id",
                      {"t": liege_to})
            if not lt or lt[0] != take:
                liege_to = winner
        conn.execute("MATCH (t:TitleNode {id: $g})-[r:DE_FACTO_VASSAL_OF]->"
                     "(:TitleNode) DELETE r", {"g": goal})
        conn.execute("MATCH (t:TitleNode {id: $g}), (l:TitleNode {id: $w}) "
                     "CREATE (t)-[:DE_FACTO_VASSAL_OF]->(l)",
                     {"g": goal, "w": liege_to})
        # A realm brought back under a liege is independent no longer
        # (military options: the stamp, not the edge, is the durable fact).
        from db import titles
        titles.clear_independent(conn, goal)
        out = {"op": kind, "title": goal, "to": liege_to}
        if take:
            out["_deed"] = titles.transfer(conn, goal, take, "war", day_ord)
            out["holder"] = take
            # A conquered county's governor served the old lord.
            conn.execute("MATCH (:Character)-[g:GOVERNS]->(t:TitleNode {id: $g}) "
                         "DELETE g", {"g": goal})
            de.refresh_heirs(conn, goal)
            more = []
            for kid in carried:
                more.append(titles.transfer(conn, kid, take, "war", day_ord))
                conn.execute("MATCH (:Character)-[g:GOVERNS]->"
                             "(t:TitleNode {id: $g}) DELETE g", {"g": kid})
                de.refresh_heirs(conn, kid)
            if more:
                out["_deeds"] = more
        return out

    if kind == "independence":
        # cb_independence (military options): the attacker walks out from
        # under his liege. A durable stamp — generate_rulers would otherwise
        # re-mirror the edge from DE_JURE at the next boot. DE_JURE stays, so
        # the old liege keeps his de jure cause to come back for him.
        from db import titles
        titles.set_independent(conn, atk, day_ord)
        return {"op": kind, "title": atk}

    if kind == "rebel_hostage":
        return {"op": kind, "attacker": atk, "defender": dfd,
                "days": int(op.get("days") or 90),
                "opinion": int(op.get("opinion") or -40)}

    if kind == "transfer_title":
        goal, claimant = war["goal_title"], war.get("claimant_cid") or ""
        if not claimant:
            return None
        crow = _one(conn, "MATCH (c:Character {id: $c}) "
                          f"WHERE {de.alive('c')} RETURN c.id", {"c": claimant})
        if not crow:
            return None   # the claimant did not live to see it
        # The ONE door for a title changing hands (military options). It
        # records no deed itself — we are inside the peace transaction.
        from db import titles
        desc = titles.transfer(conn, goal, claimant, "war", day_ord)
        conn.execute("MATCH (c:Character {id: $c})-[r:CLAIM_ON]->"
                     "(t:TitleNode {id: $g}) DELETE r",
                     {"c": claimant, "g": goal})
        # A conquered county's governor served the old lord.
        conn.execute("MATCH (:Character)-[g:GOVERNS]->(t:TitleNode {id: $g}) "
                     "DELETE g", {"g": goal})
        # OPEN_ITEMS L2861: a conquered title is filed INSIDE the winner's own
        # realm — under his highest title of a greater tier — so it adds to his
        # banners, not to the loser's liege's. A claimant with no greater
        # title files it where his own top title stands (under that title's
        # liege; free if his top is free); a landless claimant, where the
        # winning title stands. Never left sworn to the old (enemy) chain.
        rank = {"Emperor": 4, "King": 3, "Duke": 2, "Count": 1}
        gt = _one(conn, "MATCH (t:TitleNode {id: $g}) RETURN t.tier", {"g": goal})
        g_rank = rank.get(gt[0] if gt else "", 0)
        own = _rows(conn, "MATCH (c:Character {id: $c})-[:HOLDS_TITLE]->(t:TitleNode) "
                          "WHERE t.id <> $g RETURN t.id, t.tier ORDER BY t.id",
                    {"c": claimant, "g": goal})
        if not own:
            wt = _one(conn, "MATCH (t:TitleNode {id: $t}) RETURN t.tier", {"t": winner})
            own = [(winner, wt[0])] if wt and winner != goal else []
        if g_rank and own:
            from db import lieges
            anchor, a_tier = max(own, key=lambda r: rank.get(r[1], 0))
            up = anchor if rank.get(a_tier, 0) > g_rank else None
            if up is None:
                # Walk up the anchor's chain (<= 8 hops, seen set) to the first
                # title of a STRICTLY greater tier than the goal whose own chain
                # does not run through the goal: one liege hop could be
                # same-tier, inverted, or the goal itself (rev3 R3-A).
                def _through_goal(t):
                    seen2 = set()
                    while t and t not in seen2 and len(seen2) < 8:
                        if t == goal:
                            return True
                        seen2.add(t)
                        t = lieges.title_liege(conn, t)
                    return False
                cur, seen = lieges.title_liege(conn, anchor), {anchor}
                while cur and cur not in seen and len(seen) <= 8:
                    seen.add(cur)
                    if cur != goal:
                        ct = _one(conn, "MATCH (t:TitleNode {id: $t}) RETURN t.tier",
                                  {"t": cur})
                        if rank.get(ct[0] if ct else "", 0) > g_rank \
                                and not _through_goal(cur):
                            up = cur
                            break
                    cur = lieges.title_liege(conn, cur)
            if up and up != goal:
                conn.execute("MATCH (t:TitleNode {id: $g})-[r:DE_FACTO_VASSAL_OF]->"
                             "(:TitleNode) DELETE r", {"g": goal})
                conn.execute("MATCH (t:TitleNode {id: $g}), (u:TitleNode {id: $u}) "
                             "CREATE (t)-[:DE_FACTO_VASSAL_OF]->(u)",
                             {"g": goal, "u": up})
                titles.clear_independent(conn, goal)   # or lieges._free hides the edge
            # else: no greater title above — the goal keeps the edge it had
            # (rev3 R3-A: never cut a conquered title loose here).
        de.refresh_heirs(conn, goal)
        # "_deed": the title_transfer descriptor, minted POST-COMMIT by
        # _make_peace (Past as Deeds D3, R5) and stripped before the
        # applied list is stored on the war.
        return {"op": kind, "title": goal, "to": claimant, "_deed": desc}

    if kind == "depose_to_heir":
        loser_top = dfd if outcome == "attacker" else atk
        row = _one(conn,
                   "MATCH (c:Character)-[:HOLDS_TITLE]->(t:TitleNode {id: $t}) "
                   f"WHERE {de.alive('c')} "
                   "RETURN c.id, t.succession_law", {"t": loser_top})
        if not row:
            return None
        holder, law = row
        line = de.line_of_succession(conn, holder, law)
        succ = next((c for c in line if c != holder), None)
        if not succ:
            return None   # nobody to raise up; the humiliation is the gold
        from db import titles
        desc = titles.transfer(conn, loser_top, succ, "deposed", day_ord)
        de.refresh_heirs(conn, loser_top)
        # world-titles W2: the deposed man's every OTHER title (a duke's seat
        # county, a king's seat duchy and county) goes to the heir too, else the
        # seat stays with the man who was cast down. One deed each, post-commit.
        more = []
        for (tid2,) in _rows(
                conn, "MATCH (c:Character {id: $c})-[:HOLDS_TITLE]->"
                      "(t:TitleNode) RETURN t.id ORDER BY t.id", {"c": holder}):
            if tid2 == loser_top:
                continue
            more.append(titles.transfer(conn, tid2, succ, "deposed", day_ord))
            de.refresh_heirs(conn, tid2)
        return {"op": kind, "title": loser_top, "from": holder, "to": succ,
                "_deed": desc, "_deeds": more}

    if kind == "convert_state_religion":
        loser_top = dfd if outcome == "attacker" else atk
        frow = _one(conn, "MATCH (t:TitleNode {id: $t})-[:STATE_RELIGION]->"
                          "(r:ReligionNode) RETURN r.id", {"t": winner})
        if not frow:
            return None
        faith = frow[0]
        # the one door that writes a title's state faith (religion.set_state_faith); it refuses a
        # secret_only faith (atheism) whose new ruler does not profess it - the term then keeps the
        # old direct write, as before. The county's faith POLICY is dropped post-commit (see
        # faith_policy.reset below): the record is a big JSON write, never inside this transaction.
        from db import religion as religion_t
        if not religion_t.set_state_faith(conn, loser_top, faith):
            conn.execute("MATCH (t:TitleNode {id: $t})-[r:STATE_RELIGION]->"
                         "(:ReligionNode) DELETE r", {"t": loser_top})
            conn.execute("MATCH (t:TitleNode {id: $t}), (r:ReligionNode {id: $f}) "
                         "CREATE (t)-[:STATE_RELIGION]->(r)",
                         {"t": loser_top, "f": faith})
        if h01(f"convert_ruler|{war['id']}") < 0.5:
            hrow = _one(conn,
                        "MATCH (c:Character)-[:HOLDS_TITLE]->"
                        "(t:TitleNode {id: $t}) "
                        f"WHERE {de.alive('c')} RETURN c.id", {"t": loser_top})
            if hrow:
                # through religion.follow: the same edge swap, plus its faith cache and the
                # figure's bake key (a faith's own hair style; wardrobe variety 2026-12-10)
                religion_t.follow(conn, hrow[0], faith)
        return {"op": kind, "title": loser_top, "faith": faith}

    if kind == "renounce_claim":
        # Priced peace: the defender's term - the attacker's claimant gives up
        # his CLAIM_ON the goal.
        goal, claimant = war["goal_title"], war.get("claimant_cid") or ""
        if not claimant or not goal:
            return None
        if not _one(conn, "MATCH (c:Character {id: $c})-[r:CLAIM_ON]->"
                          "(t:TitleNode {id: $g}) RETURN count(r)",
                    {"c": claimant, "g": goal})[0]:
            return None
        conn.execute("MATCH (c:Character {id: $c})-[r:CLAIM_ON]->"
                     "(t:TitleNode {id: $g}) DELETE r",
                     {"c": claimant, "g": goal})
        return {"op": kind, "title": goal, "by": claimant}

    if kind == "release_prisoners":
        # D1: no ransom for a corpse (kill drops the edge; this is the
        # crash window's net).
        rows = _rows(conn, "MATCH (c:Character)-[p:PRISONER_OF]->"
                           "(t:TitleNode) WHERE p.war_id = $w "
                           "AND NOT coalesce(c.is_dead, false) "
                           "RETURN c.id, t.id, coalesce(p.ransom, 0)",
                     {"w": war["id"]})
        moved = 0
        # The coin moves through purse.transfer AFTER the commit (the "_pay" list
        # rides out with the op, like "_deed"): purse swallows a failed ledger
        # write, and a swallow inside this transaction would break its all-or-
        # nothing. Payers' balances are tracked here so the amounts are what the
        # old sequential raw debits gave.
        pay, bal = [], {}

        def _chest(t):
            # a title's chest as this plan has moved it - read ONCE, before it
            # first pays OR receives (a captor credited first and a payer later
            # must still pay from his whole chest, not from the ransom alone)
            if t not in bal:
                grow = _one(conn, "MATCH (t:TitleNode {id: $t}) "
                                  "RETURN coalesce(t.gold, 0)", {"t": t})
                bal[t] = int(grow[0]) if grow else 0
            return bal[t]

        for _cid, captor, ransom in sorted(rows):
            # half the listed ransom auto-settles: the prisoner's own
            # belligerent pays to bring his man home
            payer = dfd if captor == atk else atk
            amt = min(_chest(payer), int(ransom) // 2)
            if amt > 0:
                bal[payer] -= amt
                bal[captor] = _chest(captor) + amt
                moved += amt
                # The crown's share (finances M4): a third of every ransom
                # rides one hop up the captor's chain — period-true, and it
                # keeps a lucky field from becoming a lottery.
                lrow = _one(conn, "MATCH (t:TitleNode {id: $t})"
                                  "-[:DE_FACTO_VASSAL_OF]->(l:TitleNode) "
                                  "RETURN l.id", {"t": captor})
                cut = amt // 3
                if lrow and cut > 0:
                    bal[captor] -= cut
                    bal[lrow[0]] = _chest(lrow[0]) + cut
                pay.append((_cid, payer, captor, amt,
                            lrow[0] if (lrow and cut > 0) else ""))
        # D3: the edges go through the dungeon's transaction-safe door; the
        # state and the road home follow post-commit (dungeon.release).
        from db import dungeon as _dg_term
        _dg_term.release_war_edges(conn, war["id"])
        # M9: the freed ride home POST-COMMIT (_make_peace reads cids) —
        # residency moves must never risk the peace transaction itself.
        return ({"op": kind, "count": len(rows), "ransoms": moved,
                 "cids": sorted(r[0] for r in rows), "_pay": pay}
                if rows else None)

    return None


def _mint_truce(conn, war, day_ord, truce_days):
    if _one(conn, "MATCH (:TitleNode)-[tr:TRUCE_WITH]->(:TitleNode) "
                  "WHERE tr.war_id = $w RETURN tr.war_id LIMIT 1",
            {"w": war["id"]}):
        return
    # Realm Statecraft 3.2: every cross-side participant pair gets the truce -
    # the leaders as ever, and each ally against the foe's leader and allies,
    # so no ally can fall on the field he just fought beside.
    pairs = [(war["attacker_title"], war["defender_title"])]
    for a in side_tops(war, "attacker"):
        for d in side_tops(war, "defender"):
            if a != d and (a, d) not in pairs:
                pairs.append((a, d))
    for a, d in pairs:
        conn.execute("MATCH (a:TitleNode {id: $a}), (b:TitleNode {id: $b}) "
                     "CREATE (a)-[:TRUCE_WITH {until_day: $u, war_id: $w}]->(b)",
                     {"a": a, "b": d, "u": day_ord + int(truce_days),
                      "w": war["id"]})


# ---------------------------------------------------------------------------
# The religion seam: the reserved holy_war slot + fervor settlement.
# ---------------------------------------------------------------------------

def _write_holy_slot(conn, war_id, atk_faith, def_faith, day_ord):
    try:
        from db import religion_engine
        state = religion_engine._load_state(conn)
        state["holy_war"] = {"war_id": war_id, "faith": atk_faith,
                             "target_faith": def_faith, "started_day": day_ord}
        religion_engine._save_state(conn, state)
    except Exception as exc:
        print(f"[war] holy_war slot write skipped: {exc}")


def _clear_holy_slot(conn, war_id):
    try:
        from db import religion_engine
        state = religion_engine._load_state(conn)
        if (state.get("holy_war") or {}).get("war_id") == war_id:
            state.pop("holy_war", None)
            religion_engine._save_state(conn, state)
    except Exception as exc:
        print(f"[war] holy_war slot clear skipped: {exc}")


def _settle_holy(conn, war, outcome, day_ord):
    """Fervor is spent by war, win or lose, and the attacked faith hardens.
    Faiths come from the war's own detail (pinned at declaration) — on a won
    holy war the defender's state faith was just rewritten, so it can't be
    re-derived from the map."""
    try:
        from db import religion_engine
        det = _det(war["detail"])
        atk_faith, def_faith = det.get("atk_faith"), det.get("def_faith")
        if atk_faith:
            delta = FERVOR_HOLY_WIN if outcome == "attacker" else FERVOR_HOLY_LOSE
            religion_engine.bump_fervor(conn, atk_faith, delta, why="war")
        if def_faith:
            religion_engine.bump_fervor(conn, def_faith, FERVOR_HOLY_VICTIM,
                                        why="war")
    except Exception as exc:
        print(f"[war] holy settlement skipped: {exc}")


# ---------------------------------------------------------------------------
# Succession claims — the ONE write war adds to the death path. Called
# POST-COMMIT from death_engine.kill (never inside the kill transaction:
# a failed statement there would abort the succession under us).
# ---------------------------------------------------------------------------

def _end_invalid_war(conn, war, day_ord, reason, events=None):
    """End an invalidated active war white and record tidings explaining why."""
    det = _det(war.get("detail"))
    _make_peace(conn, war, "white", day_ord, events if events is not None else [],
                terms=[])
    a_name = _strip(det.get("atk_name") or war.get("attacker_title") or "the attacker")
    d_name = _strip(det.get("def_name") or war.get("defender_title") or "the defender")
    line = f"The war between {a_name} and {d_name} has ended without victor: {reason}."
    _mint_event(conn, war, "war_invalidated", day_ord, line)
    if player_war_side(conn, war, det):
        try:
            pid, _t = _player_and_titles(conn)
            if pid:
                _journal(conn, pid, line, f"war_invalid_{war['id']}_{day_ord}")
        except Exception:
            pass


def _invalidate_wars_on_succession(conn, dead_cid, results, day_ord):
    """Cleanly end active wars white when succession voids their cause:
    (a) claim war's claimant died, (b) excommunicated target ruler died, or
    (c) attacker and defender now answer to the same ruler / top liege."""
    wars = active_wars(conn)
    if not wars:
        return
    passed = {r.get("title_id") for r in (results or []) if r.get("title_id")}
    ctx = WarContext(conn, day_ord)
    for w in wars:
        det = _det(w.get("detail"))
        cb = w.get("cb") or ""
        atk, dfd = w["attacker_title"], w["defender_title"]
        reason = ""
        cl = w.get("claimant_cid") or ""
        if cb in ("cb_claim", "cb_succession") and cl:
            if cl == dead_cid or _one(
                    conn, "MATCH (c:Character {id: $c}) "
                          "WHERE coalesce(c.is_dead, false) = true RETURN c.id",
                    {"c": cl}):
                reason = "the claimant has died and the cause dies with him"
        if not reason and cb == "cb_excommunicated":
            if dfd in passed or w.get("goal_title") in passed:
                reason = "the excommunicated ruler has died; the cause is spent"
        if not reason and cb == "cb_independence" and ctx._liege.get(atk) != dfd:
            reason = "fealty no longer binds the two houses"
        if not reason:
            r_atk, r_dfd = ctx.ruler_of(atk), ctx.ruler_of(dfd)
            if r_atk and r_dfd and r_atk == r_dfd:
                reason = "both banners now answer to the same hand"
            elif not det.get("private") and ctx.realm_top(atk) == ctx.realm_top(dfd):
                reason = "succession has brought both sides under one crown"
        if reason:
            _end_invalid_war(conn, w, day_ord, reason)


def on_succession(conn, dead_cid, results, at_minute):
    day_ord = at_minute // 1440
    try:
        for r in results or []:
            tid = r.get("title_id")
            if not tid or r.get("via") != "blood":
                continue   # escheats and minted cousins breed no pretenders
            row = _one(conn, "MATCH (t:TitleNode {id: $t}) "
                             "RETURN t.succession_law", {"t": tid})
            law = row[0] if row else ""
            line = de.line_of_succession(conn, dead_cid, law)
            for passed in line[1:3]:
                if passed == r.get("successor_id"):
                    continue
                if _one(conn, "MATCH (c:Character {id: $c})-[cl:CLAIM_ON]->"
                              "(t:TitleNode {id: $t}) "
                              "WHERE cl.kind = 'succession' RETURN cl LIMIT 1",
                        {"c": passed, "t": tid}):
                    continue
                conn.execute(
                    "MATCH (c:Character {id: $c}), (t:TitleNode {id: $t}) "
                    "CREATE (c)-[:CLAIM_ON {kind: 'succession', "
                    "since_day: $d, expires_day: $e}]->(t)",
                    {"c": passed, "t": tid, "d": day_ord,
                     "e": day_ord + CLAIM_YEARS * 365})
    except Exception as exc:
        print(f"[war] succession claims skipped: {exc}")
    try:
        _invalidate_wars_on_succession(conn, dead_cid, results, day_ord)
    except Exception as exc:
        print(f"[war] succession war invalidation skipped: {exc}")


# ---------------------------------------------------------------------------
# News — war events mature to the player like far deaths do.
# ---------------------------------------------------------------------------

def _collapse_name(name):
    """Some worlds carry a doubled tier prefix in the title data itself
    ('Kingdom of Kingdom of New Val' — the kingdom location already bore
    'Kingdom of' and title-gen prepended it again). War text must not
    repeat it; collapse an immediate '<X> of <X> of' to one. Display only."""
    if not name:
        return name or ""
    for prefix in ("Kingdom of ", "Duchy of ", "County of "):
        dbl = prefix + prefix
        while name.startswith(dbl):
            name = name[len(prefix):]
    return name


def _strip(name):
    name = _collapse_name(name)
    for prefix in ("Kingdom of ", "Duchy of ", "County of "):
        if name and name.startswith(prefix):
            return name[len(prefix):]
    return name or ""


def _mint_event(conn, war, kind, day_ord, text):
    ev_id = f"war_ev_{war['id']}_{kind}_{day_ord}"
    if _one(conn, "MATCH (e:EventNode {id: $id}) RETURN e.id", {"id": ev_id}):
        return ev_id
    did = ""
    try:
        from db import war_deeds
        did = (war_deeds.record_event(conn, war, kind, day_ord, text=text)
               or war_deeds.deed_for_event(war["id"], kind, ev_id) or "")
    except Exception as exc:
        print(f"[war] event deed skipped: {exc}")
    at_minute = day_ord * 1440 + 600
    detail = {"war_id": war["id"], "kind": kind, "text": text,
              "news_at": at_minute + NEWS_FAR_MIN}
    if did:
        detail["deed_id"] = did
    conn.execute(
        # NB: $desc is a Kuzu parser keyword (DESC) — hence $body.
        "CREATE (e:EventNode {id: $id, description: $body, type: 'war_event', "
        "template_key: $tk, subject_id: $sub, abs_minute: $abs, "
        "created_date: $cd, state: 'occurred', detail: $det})",
        {"id": ev_id, "body": text, "tk": kind, "sub": war["id"],
         "abs": at_minute, "cd": _date_cls.fromordinal(day_ord),
         "det": json.dumps(detail)})
    return ev_id


def _player_local(conn, pid):
    """(current_county_id, held_title_set) for instant local war news/context."""
    if conn is None or not pid: return None, set()
    _p, tids = _player_and_titles(conn)
    prow = _one(conn, "MATCH (p:Character {id: $p})-[:LOCATED_IN]->(l:LocationNode) RETURN l.id ORDER BY l.id LIMIT 1", {"p": pid})
    return (_county_of(conn, prow[0]) if prow else None), set(tids or ())


def _event_is_local(conn, war_id, det_ev, pcounty, own_titles, wcache):
    if (not pcounty and not own_titles) or det_ev.get("kind") == "war_rider_taken": return False
    if pcounty and det_ev.get("county") == pcounty: return True
    if not war_id: return False
    if war_id not in wcache:
        wrow = _one(conn, "MATCH (w:WarNode {id: $id}) RETURN w.goal_title, w.detail, w.defender_title", {"id": war_id})
        wcache[war_id] = (wrow[0] or "", _det(wrow[1]), wrow[2] or "") if wrow else ("", {}, "")
    goal, wdet, dfd = wcache[war_id]
    if det_ev.get("kind") == "war_declared" and dfd and dfd in own_titles:
        return True
    sg = wdet.get("siege") or {}; sg_t = sg.get("target_title") or ""
    if sg.get("invest_day") and (sg.get("player") or sg_t in own_titles or goal in own_titles): return True
    return bool(pcounty and any(loc and _county_of(conn, loc) == pcounty for loc in (
        sg.get("target_loc"), _county_fort(conn, sg_t) if sg_t else None, _county_fort(conn, goal) if goal else None)))


def news_for_player(conn, now_min=None):
    """Matured war news (own current county / own besieged fort matures at delay=0)."""
    from datetime import timedelta
    from db import drama_engine as _de, war_deeds, word
    pid_row = _one(conn, "MATCH (p:Character) WHERE 'Player' IN p.roles RETURN p.id ORDER BY p.id LIMIT 1")
    if not pid_row: return []
    pid = pid_row[0]
    if now_min is None:
        row = _one(conn, "MATCH (g:GameState) RETURN g.current_date, g.current_time")
        if not row or row[0] is None: return []
        now_min = row[0].toordinal() * 1440 + int(row[1] or 480)
    horizon = _date_cls.fromordinal(max(1, now_min // 1440)) - timedelta(days=NEWS_LOOKBACK_DAYS)
    seat = word.seat_of(conn, pid)
    pcounty, own_titles = _player_local(conn, pid)
    wcache = {}
    for ev_id, detail, abs_min in _rows(
            conn, "MATCH (e:EventNode) WHERE e.type = 'war_event' "
                  "AND e.created_date >= $h RETURN e.id, e.detail, e.abs_minute ORDER BY e.id", {"h": horizon}):
        det = _det(detail)
        if isinstance(det.get("word"), dict) or det.get("news_at") is None: continue
        war_id = det.get("war_id") or ""
        news_at = int(det["news_at"])
        local = _event_is_local(conn, war_id, det, pcounty, own_titles, wcache)
        eff_at = (min(news_at, int(abs_min)) if abs_min is not None else max(0, news_at - NEWS_FAR_MIN)) if local else news_at
        if eff_at > now_min: continue
        kind = det.get("kind") or ""
        did = det.get("deed_id") or war_deeds.deed_for_event(war_id, kind, ev_id)
        if (did and war_deeds.player_heard_event(conn, pid, war_id, kind, did)) or (not did and _de.event_seen(conn, pid, ev_id)):
            continue
        text = det.get("text") or ""
        if not text or not seat: continue
        word.send_word(conn, facts=[text], subjects=[], origin_id=seat, scope=word.HOUSEHOLD,
                       kind="war", ev_id=ev_id, bearer=word.steward_of(conn, seat),
                       at_minute=int(eff_at), deed_id=did or (war_deeds.deed_id_of(war_id) if war_id else ""))
    return []


def provisions_pay(conn, goal, pid, pence, pay_from=None, econ_st=None, key=None):
    """Pay for the grain laid in for a besieged fort: the county's stock belongs to its folk
    (v2.19 B), so the price reaches `('folk', cap_cid)` — never a 0d free take from own folk
    and never credited to a Count TitleNode. Falls back to None only on unseeded worlds with
    no county record in econ_state. `pay_from` 'title'/'char' picks the purse."""
    from db import econ as _econ, manpower as _mp, purse as _purse
    pence = int(pence)
    if pence <= 0:
        return True
    cap_cid = _mp.county_of_title(conn, goal) or ""
    st_ref = econ_st if isinstance(econ_st, dict) else (_econ.load(conn) if cap_cid else {})
    payee = (_purse.FOLK, cap_cid) if (cap_cid and cap_cid in (st_ref.get("counties") or {})) else None
    for src in ([pay_from] if pay_from else ["title", "char"]):
        if src == "title":
            if _purse.transfer(conn, ("title", goal), payee, pence, why="siege_provisions",
                               key=key, econ_st=econ_st):
                return True
        elif pid and _purse.transfer(conn, ("char", pid), payee, pence, why="siege_provisions",
                                     key=key, econ_st=econ_st):
            return True
    return False


def _apply_prep_provisions(
    conn, war_id, econ_st=None, save_econ=True, pid=None, require_prep_flag=True,
):
    """Buy up to `PROVISIONS_SUPPLY_DAYS * garrison_men` person-days of grain
    (25 pd/sack) from the capital county's store into the seat's barn at the
    capital's `econ.price_d`, paid from the title chest or the lord's purse.
    Seeds the barn with the old countdown's remaining person-days first when
    the fort is not yet in `econ_state['barns']`."""
    if not war_id:
        return {"ok": False, "reason": "no war"}
    try:
        w = _war_now(conn, war_id)
        if not w:
            return {"ok": False, "reason": "no war"}
        det = _det(w.get("detail"))
        prep = det.get("leaguer_prep") or {}
        if require_prep_flag and not prep.get("provisions"):
            return {"ok": False, "reason": "not prepped"}
        from db import econ as _econ, manpower as _mp, purse as _purse
        if econ_st is None:
            econ_st = _econ.load(conn)
        if not econ_st.get("seeded_day"):
            return {"ok": False, "reason": "unseeded"}
        goal = w["goal_title"]
        fort_id = _county_fort(conn, goal) or ""
        if not fort_id:
            return {"ok": False, "reason": "no fort"}
        marks = econ_st.setdefault("deed_marks", {})
        mkey = f"prov|{war_id}"
        if marks.get(mkey):
            return {"ok": True, "already": True}
        ginfo = siege_garrison_of(conn, goal, target_loc=fort_id, leaguer_prep=prep)
        garrison_men = max(1, int(ginfo["garrison"]))
        cap_cid = _mp.county_of_title(conn, goal) or ""
        if not cap_cid:
            return {
                "ok": False,
                "reason": "no capital county",
                "line": "There is no county store from which to buy grain.",
            }
        unit_price = max(1, int(_econ.price_d(econ_st, cap_cid, "grain_sack")))
        stock = (_econ.county(econ_st, cap_cid).get("stock") or {})
        avail_sacks = round(max(0.0, float(stock.get("grain_sack", 0.0) or 0.0)), 2)
        if avail_sacks <= 0.0:
            return {
                "ok": False,
                "reason": "no grain in county store",
                "line": "The county granaries stand bare; there is no grain to buy for the cellars.",
            }
        if pid is None:
            pid, _ = _player_and_titles(conn)
        chest_bal = _purse.balance(conn, ("title", goal))
        char_bal = _purse.balance(conn, ("char", pid)) if pid else 0
        best_bal = max(chest_bal, char_bal)
        if best_bal < unit_price:
            return {
                "ok": False,
                "reason": "no coin — cannot pay for even one sack of grain",
                "line": "Neither the chest nor your purse can pay for a single sack "
                        "of grain. The geese stay sold.",
            }
        want_pd = PROVISIONS_SUPPLY_DAYS * garrison_men
        want_sacks = round(want_pd / 25.0, 2)
        target_sacks = round(min(want_sacks, avail_sacks), 2)
        target_cost = max(1, int(round(target_sacks * unit_price)))
        if chest_bal >= target_cost:
            buy_sacks = target_sacks
            pay_from = "title"
        elif char_bal >= target_cost:
            buy_sacks = target_sacks
            pay_from = "char"
        else:
            buy_sacks = round(min(target_sacks, float(best_bal // unit_price)), 2)
            pay_from = "title" if chest_bal >= char_bal else "char"

        took_sacks = _econ.take(econ_st, cap_cid, "grain_sack", buy_sacks)
        if took_sacks <= 0.0:
            return {
                "ok": False,
                "reason": "no grain in county store",
                "line": "The county granaries stand bare; there is no grain to buy for the cellars.",
            }
        cost_d = max(1, int(round(took_sacks * unit_price)))
        # The grain's price reaches the store's Count title (nobody, when the store is his own).
        paid = provisions_pay(conn, goal, pid, cost_d, pay_from=pay_from, econ_st=econ_st,
                              key=f"prov|{war_id}")
        if not paid:
            _econ.give(econ_st, cap_cid, "grain_sack", took_sacks)
            return {
                "ok": False,
                "reason": "no coin — cannot pay for even one sack of grain",
                "line": "Neither the chest nor your purse can pay for a single sack "
                        "of grain. The geese stay sold.",
            }

        barns = econ_st.setdefault("barns", {})
        if fort_id not in barns:
            sg = det.get("siege") or {}
            default_sup = SIEGE_PLAYER_SUPPLY if ginfo.get("player") else siege_supply_days(ginfo["tier"])
            if sg and sg.get("invest_day"):
                today_ord, _ = _econ.world_date(conn)
                base_sup = int(sg.get("supply") or default_sup)
                elapsed = max(0, int(today_ord) - int(sg.get("invest_day") or today_ord))
                days_left = max(0, base_sup - elapsed)
            else:
                days_left = int(sg.get("supply") or default_sup) if sg else default_sup
            seed_pd = max(0, days_left) * garrison_men
            if seed_pd > 0:
                _econ.barn_give(econ_st, fort_id, "grain_sack", seed_pd / 25.0)
            else:
                barns[fort_id] = {}

        _econ.barn_give(econ_st, fort_id, "grain_sack", took_sacks)
        _sync_larder(conn, econ_st, fort_id)
        marks[mkey] = max(1, int(round(took_sacks * 25.0)))
        if save_econ:
            _econ.save(conn, econ_st)
        return {
            "ok": True,
            "sacks": took_sacks,
            "paid_d": cost_d,
            "unit_price": unit_price,
        }
    except Exception as exc:
        print(f"[war] prep_provisions barn give skipped ({war_id}): {exc}")
        return {"ok": False, "reason": "error"}


def _draw_siege_barn(conn, war_id, sg, target_title, day_ord):
    """Draw any un-drained days from a besieged fort's barn when a siege ends.
    Skips already-drained days when live daily drain (`last_drain_day`) ran."""
    if not sg or not sg.get("invest_day") or sg.get("stage") == "town":
        return
    try:
        from db import econ as _econ
        econ_st = _econ.load(conn)
        if not econ_st.get("seeded_day"):
            return
        fort_id = sg.get("target_loc") or _county_fort(conn, target_title or "") or ""
        if not fort_id or fort_id not in (econ_st.get("barns") or {}):
            return
        invest_day = int(sg.get("invest_day") or 0)
        mark_key = f"sdraw|{war_id}|{invest_day}"
        marks = econ_st.setdefault("deed_marks", {})
        if mark_key in marks:
            return
        marks[mark_key] = int(day_ord)
        base_day = int(sg["last_drain_day"]) if sg.get("last_drain_day") is not None else invest_day
        rem_days = max(0, int(day_ord) - base_day)
        burn, _tm, _rm = _siege_daily_burn(sg)
        have_pd = _econ.barn_food_pd(econ_st, fort_id)
        draw_pd = min(have_pd, rem_days * burn)
        if draw_pd > 0:
            _econ.barn_eat(econ_st, fort_id, draw_pd)
        _sync_larder(conn, econ_st, fort_id)
        _econ.save(conn, econ_st)
    except Exception as exc:
        print(f"[war] siege barn draw skipped ({war_id}): {exc}")


def _journal(conn, pid, text, dedup_key):
    try:
        import player_api
        player_api._write_player_memory(pid, text, dedup_key=dedup_key)
    except Exception:
        pass   # headless runs have no player_api configured


# ---------------------------------------------------------------------------
# Hearth talk (M2b texture) — spliced into drama's ensure_seeded day loop.
# Gates on WarNode INTERVALS as-of the seeded day, never current status:
# drama's 14-day catch-up replay must seed identically under daily play
# and jumps (the equivalence invariant both engines live by).
# ---------------------------------------------------------------------------

WAR_TALK_CHANCE = 0.25


def _religion_facts(conn, day_ord):
    """The church's recorded word, as-of a day (M10): a called holy war
    (accelerant) and the Peace of God (suppression). Read-only; replay-
    identical (the facts carry their own days)."""
    out = {}
    try:
        from db import religion_engine
        state = religion_engine._load_state(conn)
        called = state.get("holy_war_called") or {}
        if called.get("faith") and \
                0 <= day_ord - int(called.get("day") or -9999) \
                <= HOLY_CALL_DAYS:
            out["called_faith"] = called["faith"]
        pog = state.get("peace_of_god") or {}
        if pog.get("faith") and int(pog.get("until_day") or 0) >= day_ord:
            out["peace_faith"] = pog["faith"]
    except Exception:
        pass
    return out


def seed_veterans_tale(conn, fort_id, day, roster, pools):
    """M10: within a season of a peace, the fireside owns the war — one
    additive 'the_veterans_tale' beat, interval-gated on WarNode ended
    days AS-OF the seeded day (the war_talk discipline)."""
    day_ord = day.toordinal()
    fresh = False
    for ed, status in _rows(conn, "MATCH (w:WarNode) RETURN w.ended_day, "
                                  "w.status"):
        if status != "ended" or not ed:
            continue
        if 0 <= day_ord - int(ed) <= VETERANS_TALE_DAYS:
            fresh = True
            break
    if not fresh:
        return 0
    if h01(f"{fort_id}|{day.isoformat()}|veterans_tale") \
            >= VETERANS_TALE_CHANCE:
        return 0
    from db import drama_engine as dr
    from datetime import timedelta
    ev_id = f"ev_{fort_id}_{day_ord}_veteran0"
    if dr._event_exists(conn, ev_id):
        return 0
    recent = dr._recent_events(
        conn, fort_id, day - timedelta(days=dr.PAIR_COOLDOWN_DAYS + 1))
    cast = dr._cast_beat(conn, fort_id, day, 90, "the_veterans_tale",
                         roster, recent)
    if not cast:
        return 0
    a, b = cast
    return 1 if dr._create_beat_event(conn, fort_id, ev_id,
                                      "the_veterans_tale", a, b, day,
                                      pools) else 0


def seed_war_talk(conn, fort_id, day, roster, pools):
    """One additive 'talk_of_the_war' beat on days the realm knew of a war.
    Pure function of (fort, day, WarNode rows); idempotent by event id."""
    day_ord = day.toordinal()
    live = False
    for sd, ed, status, detail in _rows(
            conn, "MATCH (w:WarNode) RETURN w.started_day, w.ended_day, "
                  "w.status, w.detail"):
        if status == "herald":
            continue
        det = _det(detail)
        heard = int(det.get("delivery_day") or (int(sd) + HERALD_DAYS_MAX)) + 3
        ended = int(ed) if ed else None
        if heard <= day_ord and (ended is None or day_ord <= ended):
            live = True
            break
    if not live:
        return 0
    if h01(f"{fort_id}|{day.isoformat()}|war_talk") >= WAR_TALK_CHANCE:
        return 0
    from db import drama_engine as dr
    from datetime import timedelta
    ev_id = f"ev_{fort_id}_{day_ord}_war0"
    if dr._event_exists(conn, ev_id):
        return 0
    recent = dr._recent_events(
        conn, fort_id, day - timedelta(days=dr.PAIR_COOLDOWN_DAYS + 1))
    cast = dr._cast_beat(conn, fort_id, day, 90, "talk_of_the_war",
                         roster, recent)
    if not cast:
        return 0
    a, b = cast
    return 1 if dr._create_beat_event(conn, fort_id, ev_id,
                                      "talk_of_the_war", a, b, day,
                                      pools) else 0


# ---------------------------------------------------------------------------
# Dialogue context — the realm at war, in a breath. ≤3 short lines; the
# caller's shed-order swaps it for the brief form before memories are cut.
# Only wars whose declaration news has had time to travel are common talk.
# ---------------------------------------------------------------------------

def _realm_top_of_soul(conn, cid):
    """The top title of the realm a soul lives under: his own top if he rules, else the top
    of the ruler his word answers to (lieges.ruler_of_subject). None when none is found."""
    from db import lieges
    try:
        tid = lieges.top_title(conn, cid)
        if not tid:
            ruler = lieges.ruler_of_subject(conn, cid)
            tid = lieges.top_title(conn, ruler) if ruler else None
        return lieges.realm_top_title(conn, tid) if tid else None
    except Exception:
        return None


def kin_write_war_news(conn, war, det, day_ord, text):
    """A war has just been declared: each living kinsman of the lord who lives OUTSIDE his seat,
    under a belligerent realm (the attacker's or the defender's top), writes HOME of it, in his
    own voice, by the real courier (word.send_word, scope FAR, sender = the kinsman - the drafter
    writes the letter; the facts here are data). ONCE per war per kinsman: send_word's event id
    is deterministic on (kind, subject, minute, first fact), so a replayed day, a re-read or a
    world fold records the same word and sends nothing twice. A prisoner, a dead soul, a child
    or a placeholder writes nothing; a kinsman at the lord's own seat is household (that lane
    carries the war). Returns the list of kinsmen who write."""
    from db import lieges, word
    pid = word._player(conn)
    if not pid:
        return []
    seat = word.seat_of(conn, pid)
    sides = {lieges.realm_top_title(conn, war.get("attacker_title")),
             lieges.realm_top_title(conn, war.get("defender_title"))} - {None}
    if not sides:
        return []
    lord_realm = _realm_top_of_soul(conn, pid)
    now_min = day_ord * 1440 + 600
    a = _strip(det.get("atk_name", ""))
    b = _strip(det.get("def_name", ""))
    writers = []
    for kin in sorted(word._kin(conn, pid, betrothed=False)):
        try:
            if not word._can_write(conn, kin, pid, now_min):
                continue
            row = _one(conn, "MATCH (c:Character {id: $id}) "
                             "RETURN coalesce(c.is_placeholder, false)", {"id": kin})
            if not row or row[0]:
                continue
            from db import dungeon
            if dungeon.edge_of(conn, kin):
                continue
            from db import post_engine
            home = post_engine.place_of_char(conn, kin)
            if not home or home == seat:
                continue
            if _realm_top_of_soul(conn, kin) not in sides:
                continue
            facts = [text, f"{a} wars upon {b}."]
            if war.get("holy"):
                facts.append("They call it holy.")
            facts.append("This war touches the realm the writer lives in.")
            if lord_realm and lord_realm in sides:
                facts.append("The one the writer writes to is a party to this war: their own realm is in it.")
            ev = word.send_word(conn, facts=facts, subjects=[kin], origin_id=home,
                                scope=word.FAR, kind="kin_war", sender=kin,
                                at_minute=now_min)
            if ev:
                writers.append(kin)
        except Exception as exc:
            print(f"[war] kin war word for {kin} skipped: {exc}")
    return writers


def letter_war_block(conn, writer_cid, reader_cid):
    """The wars a LETTER's writer knows of (user 11-04: 'a war is an important thing to know
    about!!!' - letters get no less than the parley's NEWS OF THE REALM AT WAR, and more): every
    raging war that touches the writer's or the reader's realm, said so, then up to two others
    of common talk. The same word-has-travelled rule as context_block. "" when none."""
    import dialogue_dynamic_ext as ddx
    try:
        row = _one(conn, "MATCH (g:GameState) RETURN g.current_date")
        today = row[0].toordinal() if row and row[0] else 0
        mine = _realm_top_of_soul(conn, writer_cid)
        theirs = _realm_top_of_soul(conn, reader_cid)
        from db import lieges
        near, far = [], []
        for w in active_wars(conn):
            if w["status"] != "raging":
                continue
            det = _det(w["detail"])
            if int(det.get("delivery_day") or 0) + 3 > today:
                continue   # word has not yet had time to travel
            a = _strip(det.get("atk_name", ""))
            b = _strip(det.get("def_name", ""))
            line = ddx.fill(ddx.DYN_WAR_LINE, atk=a, defender=b,
                            score=score_sentence(w['score'], a, b))
            if w.get("holy"):
                line += " " + ddx.DYN_WAR_HOLY
            sides = {lieges.realm_top_title(conn, w.get("attacker_title")),
                     lieges.realm_top_title(conn, w.get("defender_title"))} - {None}
            if mine and mine in sides:
                near.append(f"  * {line} " + ddx.DYN_WAR_YOURS)
            elif theirs and theirs in sides:
                near.append(f"  * {line} " + ddx.DYN_WAR_THEIRS)
            elif len(far) < 2:
                far.append(f"  * {line}")
        lines = near + far
        if not lines:
            return ""
        return ddx.DYN_WAR_HEADER_LETTER + "\n" + "\n".join(lines) + "\n"
    except Exception as exc:
        print(f"[war] letter war block skipped: {exc}")
        return ""


def siege_commander_of(conn, war, side="attacker"):
    """Read-only: {cid, name, is_ruler, title_id} for the host's live commander (or side ruler fallback)."""
    s = "defender" if str(side or "").lower() == "defender" else "attacker"
    det = _det((war or {}).get("detail")); sg = det.get("siege") or {}
    tid = (war or {}).get("attacker_title" if s == "attacker" else "defender_title") or ""
    def _ruler(t):
        r = _one(conn, f"MATCH (c:Character)-[:HOLDS_TITLE]->(x:TitleNode {{id: $t}}) WHERE {de.alive('c')} RETURN c.id ORDER BY c.id LIMIT 1", {"t": t}) if (t and conn is not None) else None
        return r[0] if r else ""
    rcid = _ruler(tid)
    host = (_hosts_of(conn, war["id"]) or {}).get(s) if (conn is not None and war and war.get("id")) else {}
    cid = _battle_commander(conn, host) if (conn is not None and host) else ""
    if not cid and s == "defender":
        lt = sg.get("target_title") or (war or {}).get("goal_title") or ""
        if lt and lt != tid: cid = _ruler(lt)
    cid = cid or rcid
    nr = _one(conn, "MATCH (c:Character {id: $c}) RETURN c.name", {"c": cid}) if (conn is not None and cid) else None
    name = (nr[0] if nr and nr[0] else "") or _strip(det.get("atk_name" if s == "attacker" else "def_name") or "the commander")
    return {"cid": cid or "", "name": name, "is_ruler": bool(cid and rcid and cid == rcid), "title_id": tid}


def context_block(conn, brief=False):
    import dialogue_dynamic_ext as ddx
    try:
        row = _one(conn, "MATCH (g:GameState) RETURN g.current_date")
        today = row[0].toordinal() if row and row[0] else 0
        pid = _player_and_titles(conn)[0] if conn is not None else None
        pcounty, tset = _player_local(conn, pid) if pid else (None, set())
        ranked = []
        for idx, w in enumerate(active_wars(conn)):
            if w["status"] != "raging": continue
            det = _det(w["detail"]); sg = det.get("siege") or {}
            side = player_war_side(conn, w, det) if conn is not None else None
            tloc = sg.get("target_loc") or (_county_fort(conn, sg.get("target_title") or w.get("goal_title") or "") if conn is not None else None)
            touches = bool(side is not None or (tset and (w.get("goal_title") in tset or sg.get("target_title") in tset))
                           or (pcounty and tloc and _county_of(conn, tloc) == pcounty))
            if not touches and int(det.get("delivery_day") or 0) + 3 > today: continue
            ranked.append((0 if side is not None else (1 if touches else 2), idx, w, det))
        ranked.sort(key=lambda item: (item[0], item[1]))
        lines = []
        for _p, _i, w, det in ranked:
            a, b = _strip(det.get("atk_name", "")), _strip(det.get("def_name", ""))
            line = ddx.fill(ddx.DYN_WAR_LINE, atk=a, defender=b, score=score_sentence(w["score"], a, b))
            lines.append(f"  * {line}" + (f" {ddx.DYN_WAR_HOLY}" if w.get("holy") else ""))
            if len(lines) >= (1 if brief else 2): break
        return (ddx.DYN_WAR_HEADER_TALK + "\n" + "\n".join(lines) + "\n\n") if lines else ""
    except Exception:
        return ""


# ---------------------------------------------------------------------------
# Read model for the HUD — the server speaks in sentences, never numbers.
# ---------------------------------------------------------------------------

def score_sentence(score, atk_name, def_name):
    import dialogue_dynamic_ext as ddx
    s = int(score)
    if abs(s) < 10:
        return ddx.DYN_WAR_SCORE_YOUNG
    if s >= 40:
        return ddx.fill(ddx.DYN_WAR_SCORE_VERY_WELL, side=atk_name)
    if s >= 10:
        return ddx.fill(ddx.DYN_WAR_SCORE_WELL, side=atk_name)
    if s <= -40:
        return ddx.fill(ddx.DYN_WAR_SCORE_VERY_WELL, side=def_name)
    return ddx.fill(ddx.DYN_WAR_SCORE_WELL, side=def_name)


def overview(conn):
    from db import war_deeds
    out = {"wars": [], "truces": []}
    prow = _one(conn, "MATCH (p:Character) WHERE 'Player' IN p.roles "
                      "RETURN p.id LIMIT 1")
    pid = prow[0] if prow else None
    for w in active_wars(conn):
        # The information war: a war the player has not HEARD of is not on
        # his panel — the map is a rumor surface, and so is this.
        if pid and not war_deeds.knows_war(conn, pid, w["id"]):
            continue
        det = _det(w["detail"])
        # Collapse doubled tier prefixes here too — wars declared BEFORE
        # the title-data fix carry them baked into their detail names.
        a = _collapse_name(det.get("atk_name", ""))
        b = _collapse_name(det.get("def_name", ""))
        if w["status"] == "herald":
            state_line = "The heralds are still on the road."
        else:
            hosts = _hosts_of(conn, w["id"])
            if "attacker" not in hosts or "defender" not in hosts:
                state_line = "The banners are gathering."
            else:
                state_line = score_sentence(w["score"], _strip(a), _strip(b))
                sg = det.get("siege") or {}
                goal_n = _strip(det.get("goal_name", "the prize"))
                if sg.get("fallen_day"):
                    state_line += f" {goal_n} is taken."
                elif sg.get("invest_day"):
                    state_line += (f" {_strip(sg.get('target_name') or goal_n)}"
                                   f" lies under leaguer.")
        card = {
            "id": w["id"],
            "line": f"{a} wars upon {b} — {det.get('cb_name', 'a grievance')}.",
            "state": state_line,
            "holy": bool(w["holy"]),
        }
        out["wars"].append(card)
    row = _one(conn, "MATCH (g:GameState) RETURN g.current_date")
    today = row[0].toordinal() if row and row[0] else 0
    # A truce names a war that ended between two realms: the lord reads it
    # only for realms he KNOWS (realm_knowledge, plan 2.1) - the same wall as
    # the war cards above (a war he has not heard of is not on his panel).
    # Both realms UNKNOWN: the line is withheld. His own are always REAL.
    sv = None
    if pid:
        try:
            from db import realm_knowledge as _rk
            sv = _rk.survey(conn, pid, today)
        except Exception as exc:
            print(f"[war] truce tier read skipped: {exc}")
    for a_id, a_name, b_id, b_name, until, t_war in _rows(
            conn, "MATCH (a:TitleNode)-[tr:TRUCE_WITH]->(b:TitleNode) "
                  "RETURN a.id, a.name, b.id, b.name, tr.until_day, tr.war_id "
                  "ORDER BY tr.until_day, a.id, b.id"):
        if until and int(until) >= today:
            if sv is not None and max(sv.tier(a_id), sv.tier(b_id)) < 1:
                # ...unless he HEARD of the war it closed (the cards above
                # admit a war by that deed; it must not vanish at peace).
                heard = bool(t_war) and bool(
                    war_deeds.knows_war(conn, pid, t_war))
                if not heard:
                    continue
            out["truces"].append(
                f"Peace holds between {_strip(a_name)} and {_strip(b_name)}.")
    return out
