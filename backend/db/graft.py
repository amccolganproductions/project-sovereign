"""
graft.py - macro economy M3: chain graft, the county's live corruption.

Doctrine (plans/macro-economy.md M3 + v2 point 6): `County.blob.corruption`
(world-gen, 5..60) was a rolled placeholder that nothing moved. It is LIVE now, built
the way banditry is (finance_roads): a BASELINE re-derived each week from durable
facts, and a weekly 5% pull toward it, for ALL counties (NPC and player alike).

  baseline = seed + THROUGHPUT (rich counties tempt) + HOARD (a fat chest tempts
             more) + LAXITY (nobody minds the store) - OVERSIGHT (an audit, a
             just or diligent ruler)

Where the facts live (one store, no schema change):
  * County.blob: `corruption` stays an INT for every existing reader (finance_roads
    reads it at 0.6x for banditry's baseline - that now moves, intended);
    `corruption_x` is the exact float carry; `corruption_wk` the replay stamp written
    in the SAME UPDATE as the value (a replayed week is a no-op: banditry's pattern);
    `corruption_seed` is the world-gen value, kept on first touch.
  * the barn take is logged in econ_state["graft_log"] (capped).

Effects at the existing seams (this module only supplies the multiplier and the take):
  render  finance_sweep.drain -> finance_policy.combined_drain(.., graft_m)  (UNDER the 0.5 floor)
  dues    an NPC count's market and workshop dues x graft_mult (finance_engine 1a;
          tuning round 2 - the rich live on dues, so graft that only touched the
          render never reached them)
  tolls   tolls.credit_treasury x graft_mult
  barn    week_step: bailiffs take corruption/5000 of the seat barn's FOOD a week
  customs cogs._evades_customs (evade odds + corruption/200; a bought officer at >= 40)
Coin lost to graft is burned (officials have no purses).

Not built (no cheap read): the "embezzlement / market-crime dooms in the county in the
last year" oversight term. Oversight is the audit window and the ruler's traits only.

ctx keys read (beyond the standing ones; all optional):
  graft_coin    this county title's monthly coin render (pence, an estimate)
  graft_median  the world median of the same
  graft_hoard   the holder's pooled treasury (his top title's gold)
  hoard_median  the world median of the same over count-tier rulers
  econ          the in-memory econ state (barns)
  fort_id       the title's seat fortification (else read from the graph)
"""
import json
import math

# ---- knobs (tuned from the balance simulation) ----
REVERT = 0.05                  # weekly pull toward the baseline (banditry's pace)
THROUGHPUT_MAX = 20            # wealth tempts: 0..+20, log-scaled against the world median
THROUGHPUT_LO_R, THROUGHPUT_HI_R = 0.25, 8.0   # ratio to median: <=1/4 -> 0, >=8x -> max
# Tuning round 2 (10-24 5-year sim: the top quartile held 20x the bottom's chest at
# the SAME corruption, 47 vs 45 - wealth bred no graft): a hoard tempts the chain
HOARD_MAX = 25                 # 0..+25, log-scaled: <=2x the median chest -> 0, >=16x -> max
HOARD_LO_R, HOARD_HI_R = 2.0, 16.0
STEWARD_OK = 8                 # +1 per stewardship point below this (8 = the skill mean, Knights II K10)
DISHONEST_STEWARD = 10         # a steward who skims
NO_STEWARD = 15                # nobody keeps the books
UNREST_LAX_AT, UNREST_LAX = 50, 5
BANKRUPT_LAX = 10              # unpaid officers help themselves
BANKRUPT_WEEKLY = 1.0          # ... and +1 a week besides, while the status holds
AUDIT_WINDOW_DAYS, AUDIT_OVERSIGHT = 180, 15
RULER_OVERSIGHT = 5            # a `just` or `diligent` ruler (once)
GRAFT_DIV = 250.0              # graft_mult = 1 - c/250  (100 -> 0.6)
BARN_DIV = 5000.0              # bailiffs take c/5000 of the barn's food a week
CUSTOMS_ODDS_DIV = 200.0       # + c/200 to the evade odds
CUSTOMS_BOUGHT_AT = 40         # at this level a non-greedy master's officer is bought
GRAFT_LOG_CAP = 200

_RULER_TOKENS = ("just", "diligent")


def _clamp(x, lo=0.0, hi=100.0):
    return max(lo, min(hi, x))


# ---------------------------------------------------------------------------
# Pure arithmetic
# ---------------------------------------------------------------------------

def corruption_of(blob):
    """The live value (0-100); the world-gen value until the first weekly step."""
    try:
        return int(_clamp(int((blob or {}).get("corruption") or 0)))
    except (TypeError, ValueError):
        return 0


def graft_mult(c_or_blob):
    """The share of the render (and the tolls) the chain leaves: 1 - c/250."""
    if isinstance(c_or_blob, dict):
        c = corruption_of(c_or_blob)
    else:
        c = _clamp(int(c_or_blob or 0))
    return 1.0 - c / GRAFT_DIV


def barn_share(c):
    """The fraction of the seat barn's food the bailiffs take in a week."""
    return _clamp(int(c or 0)) / BARN_DIV


def customs_extra(c):
    """Added to a shipmaster's evade odds."""
    return _clamp(int(c or 0)) / CUSTOMS_ODDS_DIV


def throughput_term(coin, median):
    """0..THROUGHPUT_MAX: how tempting the county's flow of coin is, log-scaled
    against the world median (the median county is about +8)."""
    if not coin or coin <= 0 or not median or median <= 0:
        return 0
    lo, hi = math.log2(THROUGHPUT_LO_R), math.log2(THROUGHPUT_HI_R)
    x = (math.log2(float(coin) / float(median)) - lo) / (hi - lo)
    return int(round(THROUGHPUT_MAX * _clamp(x, 0.0, 1.0)))


def hoard_term(gold, median):
    """0..HOARD_MAX: a treasury far above the world's median tempts every reeve
    and bailiff in the chain (log-scaled; twice the median or less is nothing)."""
    if not gold or gold <= 0 or not median or median <= 0:
        return 0
    lo, hi = math.log2(HOARD_LO_R), math.log2(HOARD_HI_R)
    x = (math.log2(float(gold) / float(median)) - lo) / (hi - lo)
    return int(round(HOARD_MAX * _clamp(x, 0.0, 1.0)))


def laxity_term(snap, unrest, bankrupt):
    """Nobody minds the store. `snap` is state["steward"][tid] (or None)."""
    lax = 0
    if not snap or not snap.get("cid"):
        lax += NO_STEWARD
    else:
        lax += max(0, STEWARD_OK - int(snap.get("stw", STEWARD_OK) or 0))
        if snap.get("honest") is False:
            lax += DISHONEST_STEWARD
    if int(unrest or 0) >= UNREST_LAX_AT:
        lax += UNREST_LAX
    if bankrupt:
        lax += BANKRUPT_LAX
    return lax


def oversight_term(audit, ruler_watchful, day_ord):
    """An audit within the window, a just or diligent ruler."""
    o = 0
    if audit and int(day_ord) - int(audit.get("day", -10 ** 9)) <= AUDIT_WINDOW_DAYS:
        o += AUDIT_OVERSIGHT
    if ruler_watchful:
        o += RULER_OVERSIGHT
    return o


def steward_relief(snap, eff):
    """Economy round 2 (S4/R6): a good steward keeps the reeves honest - one point off the baseline
    for every point of his effective skill above STEWARD_OK. A DISHONEST steward earns none (his skill
    serves himself) and nobody at all (no steward / no snapshot) earns none. `eff` is
    finance_policy.focus_steward_stat for him (the trade focus halves it)."""
    if not snap or not snap.get("cid") or snap.get("honest") is False:
        return 0
    return max(0, int(eff or 0) - STEWARD_OK)


def baseline(seed, throughput, laxity, oversight, relief=0):
    return int(_clamp(round(float(seed) + throughput + laxity - oversight - relief)))


# ---------------------------------------------------------------------------
# Reads
# ---------------------------------------------------------------------------

def _ruler_watchful(conn, holder):
    """Does the ruler carry `just` or `diligent` (visible or hidden)?"""
    if not holder:
        return False
    res = conn.execute("MATCH (c:Character {id: $id}) "
                       "RETURN c.visible_traits, c.hidden_traits", {"id": holder})
    if not res.has_next():
        return False
    r = res.get_next()
    toks = {str(t).strip().lower() for t in list(r[0] or []) + list(r[1] or [])}
    return any(t in toks for t in _RULER_TOKENS)


def _live(blob, fallback):
    """The exact live value: the float carry if it still matches the int."""
    c = blob.get("corruption")
    if c is None:
        return float(fallback)
    x = blob.get("corruption_x")
    if x is not None and round(float(x)) == int(c):
        return float(x)
    return float(c)


def barn_take(econ, fort, c, day, tid):
    """Bailiffs take c/5000 of the seat barn's food (every food good, a share
    each). Logs to econ["graft_log"] (capped). Returns the units taken."""
    if not isinstance(econ, dict) or not fort or c <= 0:
        return 0.0
    from db import econ as _econ, econ_catalog as ec
    stock = (econ.get("barns") or {}).get(fort)
    if not isinstance(stock, dict):
        return 0.0
    share = barn_share(c)
    taken = 0.0
    for g in ec.EAT_ORDER:
        have = float(stock.get(g, 0.0) or 0.0)
        if have > 0:
            taken += _econ.barn_take(econ, fort, g, round(have * share, 2))
    taken = round(taken, 2)
    if taken > 0:
        gl = econ.setdefault("graft_log", [])
        gl.append({"day": int(day), "title": tid, "fort": fort,
                   "units": taken, "c": int(c)})
        del gl[:-GRAFT_LOG_CAP]
    return taken


def _fort_of(conn, tid):
    from db import finance_engine as fe
    return fe._seat_fort(conn, tid)


# ---------------------------------------------------------------------------
# The weekly step - the chain drifts (blob writes; the barn take; no coin)
# ---------------------------------------------------------------------------

def week_step(conn, state, title, ctx):
    out = {"lines": [], "gold_delta": 0, "stmts": [], "flags": {}, "tidings": []}
    day = int(ctx.get("day_ord", 0))
    wk = day // 7                              # an absolute week: replay-safe
    tid = title["id"]
    levels = out["flags"].setdefault("corruption", {})
    blobs = ctx.get("county_blobs") or {}
    for cid in ctx.get("county_ids") or []:
        blob = blobs.get(cid)
        if blob is None:
            continue
        if int(blob.get("corruption_wk", -1)) >= wk:
            levels[cid] = corruption_of(blob)
            continue
        if "corruption_seed" not in blob:
            blob["corruption_seed"] = (corruption_of(blob)
                                       if blob.get("corruption") is not None else 25)
        seed = int(blob["corruption_seed"])
        snap = (state.get("steward") or {}).get(tid)
        unrest = int((state.get("unrest") or {}).get(tid, 0))
        debt_tid = ctx.get("top_tid") or tid      # the debt sits on the pooled top title
        from db import finance_policy as _fpol
        relief = (steward_relief(snap, _fpol.focus_steward_stat(
                      state, debt_tid if (state.get("policy") or {}).get(debt_tid) else tid,   # E2: focus is on the top title
                      snap.get("stw", 0) or 0))
                  if snap else 0)
        bankrupt = ((state.get("npc_debt") or {}).get(debt_tid) or {}).get("status") == "bankrupt"
        audit = (state.get("audit_last") or {}).get(tid)
        base = baseline(
            seed,
            throughput_term(ctx.get("graft_coin"), ctx.get("graft_median"))
            + hoard_term(ctx.get("graft_hoard"), ctx.get("hoard_median")),
            laxity_term(snap, unrest, bankrupt),
            oversight_term(audit, _ruler_watchful(conn, title.get("holder")), day), relief)
        old = _live(blob, seed)
        new = old + REVERT * (base - old) + (BANKRUPT_WEEKLY if bankrupt else 0.0)
        new = float(_clamp(round(new, 2)))
        blob["corruption"], blob["corruption_x"] = int(round(new)), round(new, 2)
        blob["corruption_wk"] = wk
        conn.execute("MATCH (l:LocationNode {id: $id}) SET l.blob = $b",
                     {"id": cid, "b": json.dumps(blob)})
        levels[cid] = blob["corruption"]
        # the bailiffs: food only, NPC and player lords alike (in-memory econ,
        # saved by the daily pass; the stamp above guards a replay)
        econ = ctx.get("econ")
        if econ:
            fort = ctx.get("fort_id") or title.get("_seat") or _fort_of(conn, tid)
            barn_take(econ, fort, blob["corruption"], day, tid)
    return out
