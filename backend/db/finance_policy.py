"""
finance_policy.py — Finances II, P3a: the steward's envelopes, unrest with
teeth, tallage, the treasury band and the officers' standing asks.

Doctrine (plans/finances-2-money-means-something.md, D0/D3/D8/D10): the lord
sets an ENVELOPE (table, repairs, alms, wage cap, works) and the steward
reacts with a backend enum, never a number the model could change; a setting
binds from the NEXT account (`policy_next` is promoted after the month's
charge — the `tax_next` ordering at finance_engine.py:474-480, so a day-30
flip buys nothing). Unrest stops being a number nobody reads: it thins the
render (`unrest_mult`, under the combined floor with banditry), a thieving
county hands the moot a theft case, and a riot holds the render at half for a
quarter. Tallage is the one-off levy that pays for it. Everything here is
pence, INT64, and every roll is keyed — no random module.

Module contract: `month_step` / `week_step` read only the `ctx` the
orchestrator builds (durable facts, no live positions) and write nothing but
`state` keys and the `stmts` they return; side effects that need the deed or
justice doors ride out as a QUEUE in state that `consume_flags` drains from
the daily pass after the month commits. The player's acts (`set_policy`,
`tallage`) are plain functions that may use the purse door.

State keys owned here (all filled with setdefault, no migration):
  policy / policy_next {title_id: envelope}   renown {title_id: int}
  tallaged {county_id: day_ord}               flight_until {county_id: day_ord}
  unrest_crime_q / unrest_crime_done {county_id: "YYYY-MM"}
Unrest itself stays finance_engine's `state["unrest"]`, keyed by the COUNT
title's id; the county->title map comes from `ctx["county_titles"]`.
"""
import datetime
import json
import math
import zlib

from db import econ_catalog as ec
from db import finance_model as fm

# ---------------------------------------------------------------------------
# The envelopes (D3)
# ---------------------------------------------------------------------------

POLICY_DEFAULTS = {"table": "customary", "repairs": "customary",
                   "alms": "customary", "wage_cap": 0, "works_auto": "off",
                   "focus": "accounts", "trade_good": "", "barn_sales": "keep",
                   "seed_loans": "customary"}
_CHOICES = {
    "table": ("lean", "customary", "lordly"),
    "repairs": ("deferred", "customary", "full"),
    "alms": ("none", "customary", "open"),
    "works_auto": ("off", "pick"),   # "repairs" was dropped: the repairs envelope is upkeep
    "focus": ("accounts", "trade", "stores"),
    "trade_good": ("",) + tuple(sorted(ec.GOODS.keys())),
    # the steward's standing order on the lord's barns (v2.19): sell nothing, or the food above a year's /
    # half a year's household reserve, to the barn's county at market (castellans.sell_surplus)
    "barn_sales": ("keep", "surplus_12", "surplus_6"),
    # the steward's standing order on seed corn (economy F2): when a county cannot sow its half, lend it
    # from the barn free, at the customary quarter, or not at all (castellans.sow_loan)
    "seed_loans": ("free", "customary", "refuse"),
}
# months of the household's eating a barn keeps back before the steward sells the rest (0 = sells nothing)
BARN_SALE_MONTHS = {"keep": 0, "surplus_12": 12, "surplus_6": 6}

FOCUS_STORES_COIN_SHARE = 0.40
FOCUS_TRADE_DUES_MULT = 1.10
FOCUS_TRADE_BUDGET_FRAC = 0.05
FOCUS_STORES_WEEKS = 8

# Board and lighting scale with the table; the orchestrator applies them to
# the existing wage-and-board and candle lines.
TABLE_BOARD_MULT = {"lean": 0.7, "customary": 1.0, "lordly": 1.5}
TABLE_LIGHT_MULT = {"lean": 0.6, "customary": 1.0, "lordly": 1.5}
TABLE_RENOWN = {"lean": -1, "customary": 0, "lordly": 1}
TABLE_OPINION = {"lean": -1, "customary": 0, "lordly": 1}
# Alms: share of the month's coin render, the unrest it eases per county, and
# the lord's piety (separate from the chapel alms rail).
ALMS_SHARE = {"none": 0.0, "customary": 0.01, "open": 0.03}
ALMS_UNREST = {"none": 0, "customary": -1, "open": -2}
ALMS_PIETY = {"none": 0, "customary": 1, "open": 2}

STEWARD_PUSHBACK_STW = 12     # a diligent steward minds a thin table
PIOUS_TRAIT = "pious"

# ---------------------------------------------------------------------------
# Unrest with teeth (D8) and the combined drain floor (D4)
# ---------------------------------------------------------------------------

UNREST_THIEVING_AT = 70       # the county turns to theft
UNREST_RIOT_AT = 85           # ...and then to riot
FLIGHT_DAYS = 90              # a riot holds the x0.5 render for a quarter
DRAIN_FLOOR = 0.5             # unrest and banditry never take more than half


def unrest_mult(unrest):
    """The render multiplier a county's unrest leaves standing."""
    u = int(unrest or 0)
    if u >= UNREST_RIOT_AT:
        return 0.5
    if u >= UNREST_THIEVING_AT:
        return 0.75
    if u >= fm.UNREST_GRUMBLE_AT:
        return 0.9
    return 1.0


def combined_drain(unrest_m, banditry_m, graft_m=1.0):
    """Unrest, banditry and the chain's graft (graft.graft_mult) together never
    take more than half the render — the death-spiral floor (D4); graft lives
    UNDER the same floor (macro economy M3)."""
    return max(DRAIN_FLOOR, float(unrest_m) * float(banditry_m) * float(graft_m))


def county_unrest_mult(state, county_id, unrest, day_ord):
    """unrest_mult, held at x0.5 for a quarter after a riot even once the
    number has fallen (state["flight_until"])."""
    m = unrest_mult(unrest)
    if int((state.get("flight_until") or {}).get(county_id, 0)) > int(day_ord):
        m = min(m, 0.5)
    return m


# ---------------------------------------------------------------------------
# Tallage (D8)
# ---------------------------------------------------------------------------

TALLAGE_COOLDOWN_D = 180      # once per county per two quarters
TALLAGE_UNREST_MAX = 40       # a restless county cannot be asked
TALLAGE_UNREST = 15
TALLAGE_ISSUE_D = 91          # the county's grievance for a season
TALLAGE_LINE = ("The reeves went from hearth to hearth for the lord's tallage "
                "and the whole county has been counting its coin since.")

# ---------------------------------------------------------------------------
# The treasury band (D10)
# ---------------------------------------------------------------------------

BAND_FACTS = {
    "empty": "The strongroom is all but bare; there is not half a month's "
             "bills in it.",
    "lean": "The coffers are thin; a month or two of bills would clear them.",
    "sound": "The coffers are sound; the household's bills are covered for "
             "the better part of a year.",
    "rich": "The strongroom is heavy with coin; the household could live on "
            "it for years.",
}


def treasury_band(gold, expenses_est):
    """empty / lean / sound / rich by months of expenses the treasury covers
    (< 0.5 / < 2 / < 6 / more)."""
    gold, exp = int(gold or 0), int(expenses_est or 0)
    if exp <= 0:
        return "rich" if gold > 0 else "empty"
    months = gold / exp
    if months < 0.5:
        return "empty"
    if months < 2:
        return "lean"
    if months < 6:
        return "sound"
    return "rich"


def band_facts(band):
    """ONE fixed narration line for the hall FACTS section (narration may be
    fixed; it is not a spoken line)."""
    return BAND_FACTS.get(band, "")


# ---------------------------------------------------------------------------
# Small helpers
# ---------------------------------------------------------------------------

def _h01(key):
    return (zlib.crc32(key.encode()) % 100_000) / 100_000.0


def _rows(conn, query, params=None):
    res = conn.execute(query, params or {})
    out = []
    while res.has_next():
        out.append(res.get_next())
    return out


def _one(conn, query, params=None):
    r = _rows(conn, query, params)
    return r[0] if r else None


def _month_key(ctx):
    return f"{int(ctx['year']):04d}-{int(ctx['month']):02d}"


HOUSEHOLD_KEYS = frozenset({"table", "repairs", "alms", "works_auto", "focus", "trade_good"})


def _bind_household(conn, state, pid="", title_id=""):
    ht_map = (state.get("household_top") or {}) if isinstance(state, dict) else {}
    if conn is not None:
        holder = str(pid or "")
        if not holder and title_id:
            hrow = _one(conn, "MATCH (c:Character)-[:HOLDS_TITLE]->(t:TitleNode {id: $t}) WHERE coalesce(c.is_dead, false) = false RETURN c.id ORDER BY c.id LIMIT 1", {"t": title_id})
            holder = str(hrow[0]) if hrow and hrow[0] else ""
        if holder:
            from db import finance_engine as fe
            ranked = [str(r[0]) for r in fe.ranked_held_titles(conn, holder)]
            if ranked:
                top = ranked[0]
                if isinstance(state, dict):
                    m = state.setdefault("household_top", {})
                    for k in [x for x, v in list(m.items()) if v == top and x not in ranked]: m.pop(k, None)
                    for t in ranked: m[t] = top
                return top, ranked
    top = str(ht_map.get(title_id) or title_id or "")
    return top, sorted({t for t, v in ht_map.items() if v == top} | ({top} if top else set()))


def _next_shown(state, title_id, conn=None):
    top_tid, _grp = _bind_household(conn, state, title_id=title_id)
    nxt_map = state.get("policy_next") or {}
    top_nxt = {k: v for k, v in (nxt_map.get(top_tid) or {}).items() if k in HOUSEHOLD_KEYS} if top_tid and top_tid != title_id else {}
    own_nxt = dict(nxt_map.get(title_id) or {})
    merged = {**top_nxt, **own_nxt} if (top_nxt or own_nxt) else None
    if not merged: return None
    for k in ("works_auto", "focus", "trade_good", "barn_sales", "seed_loans"):
        if k in merged and merged[k] not in _CHOICES[k]: merged[k] = POLICY_DEFAULTS[k]
    return merged


def policy_of(state, title_id, conn=None):
    top_tid, _grp = _bind_household(conn, state, title_id=title_id)
    pol_map, out = (state.get("policy") or {}), dict(POLICY_DEFAULTS)
    if top_tid and top_tid != title_id:
        out.update({k: v for k, v in (pol_map.get(top_tid) or {}).items() if k in HOUSEHOLD_KEYS})
    out.update(pol_map.get(title_id) or {})
    for k in ("works_auto", "focus", "trade_good", "barn_sales", "seed_loans"):
        if out.get(k) not in _CHOICES[k]: out[k] = POLICY_DEFAULTS[k]
    return out


def focus_steward_stat(state, title_id, stw):
    """Under 'trade' focus the steward's render factor runs at half his skill
    while he is at the market; otherwise his full stewardship applies."""
    val = max(0, int(stw))
    if policy_of(state, title_id).get("focus") == "trade":
        return val // 2
    return val


def focus_coin_share(state, title_id):
    """Under 'stores' focus the render is 60% in kind (40% coin); otherwise
    finance_model.COIN_SHARE (70% coin, 30% in kind)."""
    if policy_of(state, title_id).get("focus") == "stores":
        return float(FOCUS_STORES_COIN_SHARE)
    return float(fm.COIN_SHARE)


def focus_dues_mult(state, title_id):
    """Under 'trade' focus market dues in the lord's counties are +10%."""
    if policy_of(state, title_id).get("focus") == "trade":
        return float(FOCUS_TRADE_DUES_MULT)
    return 1.0


def promote(state, title_id):
    """Move policy_next -> policy across the household group (OI-3059)."""
    top_tid, grp = _bind_household(None, state, title_id=title_id)
    nxt_map, eff_top = (state.get("policy_next") or {}), (top_tid or title_id)
    popped = {t: nxt_map.pop(t) for t in sorted(set(grp) | {title_id, eff_top}) if t and t in nxt_map}
    if not popped: return False
    pol_map = state.setdefault("policy", {})
    hh_nxt = {}
    for src in [eff_top, title_id] + [t for t in sorted(popped) if t not in (eff_top, title_id)]:
        if src in popped:
            for k, v in popped[src].items():
                if k in HOUSEHOLD_KEYS and k not in hh_nxt: hh_nxt[k] = v
    pol_map[eff_top] = {**policy_of(state, eff_top), **hh_nxt,
                        **{k: v for k, v in (popped.get(eff_top) or {}).items() if k not in HOUSEHOLD_KEYS}}
    for t in sorted(set(grp) | {title_id}):
        if t and t != eff_top:
            cur_sub = pol_map.setdefault(t, {})
            for k in HOUSEHOLD_KEYS: cur_sub.pop(k, None)
            if t in popped:
                cur_sub.update({k: v for k, v in popped[t].items() if k not in HOUSEHOLD_KEYS})
    return True


def _county_titles(title_id, ctx):
    """{county_id: the Count title whose unrest it is}. A Count title owns its
    one county; a higher title's orchestrator supplies ctx["county_titles"];
    failing both the county id stands in (no unrest is then found, which is
    harmless)."""
    given = ctx.get("county_titles")
    if given:
        return dict(given)
    ids = list(ctx.get("county_ids") or [])
    if len(ids) == 1:
        return {ids[0]: title_id}
    return {c: c for c in ids}


def _unrest_of(state, ctitles, county_id):
    return int((state.get("unrest") or {}).get(ctitles.get(county_id, county_id), 0))


# ---------------------------------------------------------------------------
# set_policy — the lord's hand on the book; the steward reacts
# ---------------------------------------------------------------------------

def _held(conn, pid, title_id):
    return bool(_one(conn, "MATCH (c:Character {id: $p})-[:HOLDS_TITLE]->"
                           "(t:TitleNode {id: $t}) RETURN t.id",
                     {"p": pid, "t": title_id}))


def set_policy(conn, pid, title_id, **changes):
    """Set envelope values (and, through the steward's own door, a light or
    customary tax). Binds from the next account. Returns {ok, objection,
    objector, policy_next, ...}; objection is none / grumbles /
    refuses_until_council and is the steward's (or, for a wage cap, the
    marshal's) stance — a backend enum, the model only voices it."""
    from db import finance_engine as fe
    if "first_care" in changes:
        fc = changes.pop("first_care")
        if "focus" not in changes:
            changes["focus"] = fc
    tax = changes.pop("tax", None)
    for key, val in changes.items():
        if key == "wage_cap":
            if isinstance(val, bool) or not isinstance(val, int) or val < 0:
                return {"ok": False, "reason": "a wage cap is a sum of pence, "
                                               "or 0 for none"}
        elif key not in _CHOICES or val not in _CHOICES[key]:
            return {"ok": False, "reason": f"no such setting: {key}={val!r}"}
    if tax is not None and tax not in fm.TAX_MULT:
        return {"ok": False, "reason": "no such rate"}
    if not _held(conn, pid, title_id):
        return {"ok": False, "reason": "that seal is not yours"}

    objection, objector, out = "none", None, {}
    if tax == "harsh":
        # Harsh and tallage are the council's (D3): the steward will not
        # write it into the book on the lord's word alone.
        objection, objector = "refuses_until_council", "steward"
        out["tax_applied"] = False
    elif tax is not None:
        res = fe.set_tax(conn, pid, title_id, tax)   # saves its own state
        if not res.get("ok"):
            return res
        out["tax_applied"] = True
    if not changes:
        return {"ok": objection == "none", "objection": objection,
                "objector": objector, "policy_next": None,
                **({"reason": "the steward will not set a harsh rate on his "
                              "own say; put it to the council"}
                   if objection != "none" else {}), **out}

    state = fe._load_state(conn)       # AFTER set_tax saved its own copy
    top_tid, grp = _bind_household(conn, state, pid=pid, title_id=title_id)
    eff_top = top_tid or title_id
    snap = ((state.get("steward") or {}).get(title_id)
            or (state.get("steward") or {}).get(eff_top) or {})
    traits = {str(t).strip().lower() for t in (snap.get("traits") or [])}
    diligent = int(snap.get("stw") or 0) >= STEWARD_PUSHBACK_STW
    if objection == "none":
        if diligent and (changes.get("table") == "lean"
                         or changes.get("repairs") == "deferred"):
            objection, objector = "grumbles", "steward"
        elif changes.get("alms") == "none" and PIOUS_TRAIT in traits:
            objection, objector = "grumbles", "steward"
        elif changes.get("wage_cap"):
            objection, objector = "grumbles", "marshal"   # the men it pays off
    hh_changes = {k: v for k, v in changes.items() if k in HOUSEHOLD_KEYS}
    local_changes = {k: v for k, v in changes.items() if k not in HOUSEHOLD_KEYS}
    nxt_map = state.setdefault("policy_next", {})
    if hh_changes:
        base_top = {**policy_of(state, eff_top, conn=conn), **(nxt_map.get(eff_top) or {}), **hh_changes}
        nxt_map[eff_top] = base_top
        for t in grp:
            if t != eff_top:
                nxt_map[t] = {**policy_of(state, t, conn=conn), **(nxt_map.get(t) or {}), **hh_changes}
    if local_changes:
        nxt_map[title_id] = {**policy_of(state, title_id, conn=conn), **(nxt_map.get(title_id) or {}), **local_changes}
    nxt = nxt_map.get(title_id) or nxt_map.get(eff_top)
    fe._save_state(conn, state)
    return {"ok": True, "objection": objection, "objector": objector,
            "policy_next": nxt, "bound_title_id": eff_top if hh_changes else title_id, **out}


# ---------------------------------------------------------------------------
# The sweeps
# ---------------------------------------------------------------------------

def unrest_flags(state, title_id, ctx):
    """{"unrest_crime": [counties >= 70], "riot": [counties >= 85]} from the
    unrest the orchestrator has already drifted. A riot arms
    state["flight_until"] so the x0.5 render holds for a quarter; the stamp is
    a pure function of day_ord, so a replay writes the same value."""
    ctitles = _county_titles(title_id, ctx)
    crime, riot = [], []
    for county in sorted(ctx.get("county_ids") or []):
        u = _unrest_of(state, ctitles, county)
        if u >= UNREST_THIEVING_AT:
            crime.append(county)
        if u >= UNREST_RIOT_AT:
            riot.append(county)
            fly = state.setdefault("flight_until", {})
            fly[county] = max(int(fly.get(county, 0)),
                              int(ctx["day_ord"]) + FLIGHT_DAYS)
    return {"unrest_crime": crime, "riot": riot}


def month_step(conn, state, title, ctx):
    """The envelope's month: board and lighting multipliers, the alms charge
    (waterfall step "alms"), unrest and renown and opinion flags, and the
    teeth of a restless county. Writes nothing itself (no stmts)."""
    tid = title["id"]
    pol = policy_of(state, tid)
    table, alms = pol["table"], pol["alms"]
    flags = {"board_mult": TABLE_BOARD_MULT[table],
             "lighting_mult": TABLE_LIGHT_MULT[table]}
    lines, gold_delta, tidings = [], 0, []
    counties = list(ctx.get("county_ids") or [])

    coin = sum(int(v) for v in (ctx.get("coin_render") or {}).values())
    charge = int(round(coin * ALMS_SHARE[alms]))
    if charge > 0:
        # "split": each county's share of the charge, by its render - the engine credits what
        # the waterfall paid to those counties' folk_d (the poor receive it; scarcity v2.15 B)
        split = {c: int(round(int(v) * ALMS_SHARE[alms]))
                 for c, v in sorted((ctx.get("coin_render") or {}).items()) if int(v) > 0}
        lines.append({"label": "Alms to the poor of the county" if alms ==
                      "customary" else "Alms thrown open to the poor",
                      "amount": -charge, "step": "alms", "split": split})
        gold_delta -= charge
    if ALMS_UNREST[alms] and counties:
        flags["unrest_delta"] = {c: ALMS_UNREST[alms] for c in counties}
    if ALMS_PIETY[alms] and title.get("holder_cid"):
        flags["piety"] = [(title["holder_cid"], ALMS_PIETY[alms])]

    nudges = [(snap["cid"], TABLE_OPINION[table])
              for snap in (ctx.get("steward"), ctx.get("marshal"))
              if snap and snap.get("cid") and TABLE_OPINION[table]
              and snap["cid"] != title.get("holder_cid")]
    if nudges:
        flags["opinion_nudges"] = nudges
    if TABLE_RENOWN[table]:
        flags["renown_delta"] = TABLE_RENOWN[table]

    teeth = unrest_flags(state, tid, ctx)
    if teeth["unrest_crime"]:
        flags["unrest_crime"] = teeth["unrest_crime"]
        q = state.setdefault("unrest_crime_q", {})
        for county in teeth["unrest_crime"]:
            q[county] = _month_key(ctx)
    blobs = ctx.get("county_blobs") or {}
    if teeth["riot"]:
        flags["riot"] = teeth["riot"]
        for county in teeth["riot"]:
            name = (blobs.get(county) or {}).get("name") or "the county"
            tidings.append(f"The folk of {name} have risen against the "
                           "reeves; nothing is being paid.")
    return {"lines": lines, "gold_delta": gold_delta, "stmts": [],
            "flags": flags, "tidings": tidings}


def apply_flags(state, title, ctx, flags):
    """Apply the state-resident flags month_step returned: renown (a plain
    int) and the alms unrest deltas, clamped 0..100 on the Count title the
    county belongs to. Opinion nudges and piety are the orchestrator's (they
    touch the graph)."""
    tid = title["id"]
    if flags.get("renown_delta"):
        ren = state.setdefault("renown", {})
        ren[tid] = int(ren.get(tid, 0)) + int(flags["renown_delta"])
    ctitles = _county_titles(tid, ctx)
    unrest = state.setdefault("unrest", {})
    for county, delta in sorted((flags.get("unrest_delta") or {}).items()):
        key = ctitles.get(county, county)
        unrest[key] = max(0, min(100, int(unrest.get(key, 0)) + int(delta)))


def _steward_stw(conn, state, tid, ctx=None):
    """Resolve the title steward's 0-20 stewardship via finance_engine.stewardship_of
    when a character id is known, respecting an explicit override in state/ctx."""
    from db import finance_engine as fe
    snap = (ctx or {}).get("steward") or ((state.get("steward") or {}).get(tid) or {})
    if isinstance(snap, dict) and snap.get("stw") is not None and not snap.get("cid"):
        return max(0, min(20, int(snap["stw"])))
    cid = snap.get("cid") if isinstance(snap, dict) else ""
    if cid and conn is not None:
        db_stw = fe.stewardship_of(conn, cid)
        if isinstance(snap, dict) and snap.get("stw") is not None and int(snap["stw"]) != db_stw:
            return max(0, min(20, int(snap["stw"])))
        return max(0, min(20, int(db_stw)))
    if isinstance(snap, dict) and snap.get("stw") is not None:
        return max(0, min(20, int(snap["stw"])))
    return 8


def rank_trade_runs(econ_st, good, cap_cid, candidates, stw, seed_key=""):
    """Rank candidate runs (origin_cid, dest_cid) for `good` by margin
    (econ.price_d(dest) - econ.price_d(origin)) with h01-keyed noise scaled by
    (20 - stw) / 20. Higher stewardship shrinks the noise to 0 at stw=20."""
    from db import econ
    s = max(0.0, min(20.0, float(stw)))
    err_scale = (20.0 - s) / 20.0
    norm = []
    for item in candidates or []:
        if isinstance(item, dict):
            o_cid, d_cid = str(item["origin_cid"]), str(item["dest_cid"])
        else:
            o_cid, d_cid = str(item[0]), str(item[1])
        p_orig = int(econ.price_d(econ_st, o_cid, good))
        p_dest = int(econ.price_d(econ_st, d_cid, good))
        norm.append((o_cid, d_cid, float(p_dest - p_orig)))
    if not norm:
        return []
    spread = max([abs(m) for _, _, m in norm] + [float(ec.good_base_d(good) or 10), 10.0]) * 2.0
    out = []
    for o_cid, d_cid, true_margin in sorted(norm, key=lambda x: (x[0], x[1])):
        u = _h01(f"focus_trade|{seed_key}|{o_cid}|{d_cid}|{good}") * 2.0 - 1.0
        noise = u * err_scale * spread
        noisy_margin = true_margin + noise
        out.append({
            "origin_cid": o_cid,
            "dest_cid": d_cid,
            "true_margin": true_margin,
            "noisy_margin": noisy_margin,
            "noise": noise,
            "error": abs(noise),
        })
    out.sort(key=lambda r: (-r["noisy_margin"], -r["true_margin"],
                            r["origin_cid"], r["dest_cid"]))
    return out


def _treasury_of(conn, tid, title):
    if conn is not None:
        row = _one(conn, "MATCH (t:TitleNode {id: $t}) RETURN coalesce(t.gold, 0)",
                   {"t": tid})
        if row is not None and int(row[0] or 0) > 0:
            return int(row[0])
    return max(0, int((title or {}).get("gold") or 0))


def _capital_county_of(conn, title, ctx):
    """Resolve the title's capital county: explicit capital_cid first, then
    ctx['county_ids'][0] for a Count title, then manpower.county_of_title for
    a realm title (Duke/King/Emperor)."""
    cap_cid = (title or {}).get("capital_cid")
    if cap_cid:
        return cap_cid
    tier = (title or {}).get("tier") or "Count"
    cids = list((ctx or {}).get("county_ids") or [])
    if tier == "Count" and cids:
        return cids[0]
    tid = (title or {}).get("id")
    if conn is not None and tid:
        try:
            from db import manpower as _mp
            resolved = _mp.county_of_title(conn, tid)
            if resolved:
                return resolved
        except Exception:
            pass
    return cids[0] if cids else None


def _week_focus_trade(conn, state, title, ctx):
    """Under 'trade' focus: sponsor at most one merchant train a week for
    trade_good through merchant_travel.sponsor within 5% of the treasury."""
    from db import econ, merchant_travel as mt, purse
    tid = title["id"]
    pol = policy_of(state, tid)
    good = pol.get("trade_good") or ""
    econ_st = (ctx or {}).get("econ")
    if pol.get("focus") != "trade" or not good or good not in ec.GOODS:
        return None
    if not isinstance(econ_st, dict):
        return None
    day = int(ctx["day_ord"])
    week = day // 7
    if (state.get("focus_trade_week") or {}).get(tid) == week:
        return None
    pid = title.get("holder_cid") or title.get("holder") or (ctx or {}).get("holder_cid") or ""
    if not pid:
        return None
    treasury = _treasury_of(conn, tid, title)
    budget = int(treasury * FOCUS_TRADE_BUDGET_FRAC)
    if budget <= 0:
        return None

    cap_cid = _capital_county_of(conn, title, ctx)
    w = mt.hop_table(conn)
    markets = sorted((w.get("market") or {}).keys())
    hops = w.get("hops") or {}

    def _has_surplus(cid):
        if good in econ.surplus_goods(econ_st, cid):
            return True
        try:
            return good in (mt.produce_of_county(conn, cid) or ())
        except Exception:
            return False

    candidates = []
    if cap_cid and cap_cid in (w.get("market") or {}) and _has_surplus(cap_cid):
        for d_cid in sorted((hops.get(cap_cid) or {}).keys()):
            if d_cid != cap_cid:
                candidates.append((cap_cid, d_cid))
    for o_cid in markets:
        if o_cid == cap_cid or not _has_surplus(o_cid):
            continue
        if cap_cid and cap_cid in (hops.get(o_cid) or {}):
            candidates.append((o_cid, cap_cid))
        else:
            for d_cid in sorted((hops.get(o_cid) or {}).keys()):
                if d_cid != o_cid:
                    candidates.append((o_cid, d_cid))
                    break
    if not candidates:
        for o_cid in markets:
            if not _has_surplus(o_cid):
                continue
            for d_cid in sorted((hops.get(o_cid) or {}).keys()):
                if d_cid != o_cid:
                    candidates.append((o_cid, d_cid))

    stw = _steward_stw(conn, state, tid, ctx)
    ranked = rank_trade_runs(econ_st, good, cap_cid or "", candidates, stw,
                             seed_key=f"{tid}|{week}")
    if not ranked:
        return None

    crow = _one(conn, "MATCH (c:Character {id: $c}) RETURN coalesce(c.gold, 0)",
                {"c": pid})
    orig_char_gold = int(crow[0]) if crow else 0
    seen_origins = set()
    for cand in ranked:
        o_cid = cand["origin_cid"]
        if o_cid in seen_origins:
            continue
        seen_origins.add(o_cid)
        sid = (w.get("market") or {}).get(o_cid)
        if not sid:
            continue
        msid = mt.market_structure_of(conn, sid)
        targets = [x for x in (msid, sid) if x]
        for target_id in targets:
            orig_prod_fn = getattr(mt, "produce_of_county", None)
            try:
                conn.execute("MATCH (c:Character {id: $c}) SET c.gold = $g",
                             {"c": pid, "g": budget})
                if callable(orig_prod_fn):
                    def _prod_wrap(c_, cid_, state=None, _orig=orig_prod_fn):
                        base = list(_orig(c_, cid_, state) if state is not None else _orig(c_, cid_))
                        for g_ in econ.surplus_goods(econ_st, cid_):
                            if g_ not in base:
                                base.append(g_)
                        return base
                    mt.produce_of_county = _prod_wrap
                try:
                    res = mt.sponsor(conn, pid, target_id, good, econ=econ_st)
                except TypeError:
                    res = mt.sponsor(conn, pid, target_id, good)
            finally:
                if callable(orig_prod_fn):
                    mt.produce_of_county = orig_prod_fn
                conn.execute("MATCH (c:Character {id: $c}) SET c.gold = $g",
                             {"c": pid, "g": orig_char_gold})
            if isinstance(res, dict) and res.get("ok"):
                stake_d = int(res.get("stake_d") or 0)
                if stake_d > 0:
                    paid = purse.transfer(
                        conn, (purse.TITLE, tid), None, stake_d,
                        "Steward's sponsored merchant train",
                        key=f"focus_trade|{tid}|{week}", day_ord=day)
                    if paid <= 0 and int(title.get("gold") or 0) >= stake_d:
                        title["gold"] = int(title["gold"]) - stake_d
                    elif paid > 0 and "gold" in title:
                        title["gold"] = max(0, int(title["gold"]) - paid)
                state.setdefault("focus_trade_week", {})[tid] = week
                res["origin_cid"] = o_cid
                res["dest_cid"] = cand["dest_cid"]
                res["picked_run"] = cand
                return res
    return None


def _week_focus_stores(conn, state, title, ctx):
    """Under 'stores' focus: buy food from the lord's best-fed held county
    whose band is Enough or better into the seat's barn up to 8 weeks of
    household need."""
    from db import econ, finance_engine as fe, purse
    tid = title["id"]
    pol = policy_of(state, tid)
    econ_st = (ctx or {}).get("econ")
    if pol.get("focus") != "stores" or not isinstance(econ_st, dict):
        return None
    day = int(ctx["day_ord"])
    week = day // 7
    if (state.get("focus_stores_week") or {}).get(tid) == week:
        return None
    cap_cid = _capital_county_of(conn, title, ctx)
    if not cap_cid:
        return None
    fort_id = (ctx.get("fort_id") or title.get("_seat")
               or fe._seat_fort(conn, tid) or cap_cid)
    default_heads = fe._wage_quota(fm.HOUSEHOLD_TIER.get(title.get("tier") or "Count", 2))[1]
    heads = max(1, int(ctx.get("household_heads")
                       or title.get("household_size")
                       or title.get("_heads")
                       or default_heads or 8))
    target_pd = int(round(FOCUS_STORES_WEEKS * heads * (fm.EAT_DAYS_PER_HEAD_M / 4.0)))
    have_pd = int(econ.barn_food_pd(econ_st, fort_id))
    need_pd = max(0, target_pd - have_pd)
    if need_pd <= 0:
        return None
    held_cids = []
    for c in list((ctx or {}).get("county_ids") or []) + list((title or {}).get("county_ids") or []) + [cap_cid]:
        if c and c not in held_cids:
            held_cids.append(c)
    holder = (title.get("holder_cid") or title.get("holder")
              or (ctx or {}).get("holder_cid") or "")
    if conn is not None and holder:
        try:
            for r in _rows(
                conn,
                "MATCH (c:Character {id: $h})-[:HOLDS_TITLE]->(:TitleNode)"
                "-[:CAPITAL_LOCATION]->(l:LocationNode {type: 'County'}) "
                "RETURN DISTINCT l.id ORDER BY l.id",
                {"h": holder},
            ):
                if r and r[0] and r[0] not in held_cids:
                    held_cids.append(r[0])
        except Exception:
            pass
    good = "grain_sack"
    candidates = []
    for cid in sorted(held_cids):
        if econ.is_siege_cut(econ_st, cid):
            continue
        c_band = econ.band_of(econ_st, cid)
        if c_band not in (ec.BAND_PLENTY, ec.BAND_ENOUGH):
            continue
        c_stock = (econ.county(econ_st, cid).get("stock") or {})
        avail_u = int(float(c_stock.get(good, 0.0) or 0.0))
        if avail_u <= 0:
            continue
        candidates.append((
            -(1 if c_band == ec.BAND_PLENTY else 0),
            -avail_u,
            -int(econ.food_pd(c_stock)),
            cid,
        ))
    if not candidates:
        state.setdefault("focus_stores_week", {})[tid] = week
        if (title.get("is_player") is not False
                and (ctx or {}).get("is_player") is not False):
            tids = state.setdefault("tidings", [])
            tids.append("The steward finds no grain to spare in your counties.")
            del tids[:-6]
        return None
    candidates.sort()
    src_cid = candidates[0][3]
    avail_units = -candidates[0][1]
    pd_per_unit = max(1, int(ec.good_food_pd(good)))
    unit_price = max(1, int(econ.price_d(econ_st, src_cid, good)))
    units_needed = int(math.ceil(need_pd / float(pd_per_unit)))
    treasury = _treasury_of(conn, tid, title)
    affordable = treasury // unit_price
    buy_units = min(units_needed, avail_units, affordable)
    if buy_units <= 0:
        return None
    cost_d = buy_units * unit_price
    # The grain is bought from the county's folk - the husbandmen and the market that sold it - so
    # the coin goes to that county's folk_d (scarcity v2.15 B; was: burned), the county's Count taking
    # his MARKET DUES on the sale like every sale out of a stock (v2.19 P3; v2.19 B). A lord buying
    # from his OWN county pays the folk, and keeps the dues, which are his.
    from db import merchant_travel as _mt
    _ctid = _mt.county_titles(conn).get(src_cid, "")
    _dues = _mt.market_dues(cost_d, _mt.charter_mult(econ_st, src_cid)) if _ctid else 0
    paid = _mt.folk_sell(
        conn, econ_st, src_cid, _ctid, cost_d, _dues, (purse.TITLE, tid),
        key=f"focus_stores|{tid}|{week}", day_ord=day, why="Steward's food purchase for the barn")
    if paid <= 0 and int(title.get("gold") or 0) >= cost_d:
        paid = cost_d
        title["gold"] = int(title["gold"]) - cost_d
    elif paid > 0 and "gold" in title:
        title["gold"] = max(0, int(title["gold"]) - (paid - (_dues if _ctid == tid else 0)))
    actual_units = paid // unit_price
    if actual_units <= 0:
        return None
    took = econ.take(econ_st, src_cid, good, actual_units)
    if took <= 0:
        return None
    econ.barn_give(econ_st, fort_id, good, took, conn=conn)
    state.setdefault("focus_stores_week", {})[tid] = week
    return {"ok": True, "fort_id": fort_id, "source_cid": src_cid, "good": good,
            "units": int(round(took)), "paid_d": paid,
            "band": econ.band_of(econ_st, cap_cid)}


def _week_stock_cellar(conn, state, title, ctx):
    """Under 'stores' focus or customary/lordly table, stock modest ale_cask
    (and wine_cask when available in county) into the seat barn."""
    from db import econ, finance_engine as fe, merchant_travel as _mt, purse
    tid, pol, econ_st = title["id"], policy_of(state, title["id"]), (ctx or {}).get("econ")
    if not isinstance(econ_st, dict) or (pol.get("focus") != "stores" and pol.get("table") not in ("customary", "lordly")):
        return None
    day, week = int(ctx["day_ord"]), int(ctx["day_ord"]) // 7
    if (state.get("cellar_stock_week") or {}).get(tid) == week:
        return None
    cap_cid = _capital_county_of(conn, title, ctx)
    fort_id = ctx.get("fort_id") or title.get("_seat") or fe._seat_fort(conn, tid) or cap_cid
    if not cap_cid or not fort_id or econ.is_siege_cut(econ_st, cap_cid) or econ.is_fort_besieged(econ_st, fort_id):
        return None
    default_heads = fe._wage_quota(fm.HOUSEHOLD_TIER.get(title.get("tier") or "Count", 2))[1]
    heads = max(1, int(ctx.get("household_heads") or title.get("household_size") or title.get("_heads") or default_heads or 8))
    c_stock = econ.county(econ_st, cap_cid).get("stock") or {}
    wants = ([("ale_cask", max(2.0, round(heads * 0.45, 1)), 4)]
             if econ.band_of(econ_st, cap_cid) in (ec.BAND_PLENTY, ec.BAND_ENOUGH) else [])
    if pol.get("table") == "lordly" or pol.get("focus") == "stores":
        wants.append(("wine_cask", max(1.0, round(heads * 0.10, 1)), 2))
    bought, total_paid = {}, 0
    _ctid = _mt.county_titles(conn).get(cap_cid, "") if conn is not None else ""
    for g, target_u, cap_wk in wants:
        need_u = int(math.ceil(max(0.0, target_u - econ.barn_stock(econ_st, fort_id, g))))
        avail_u = int(float(c_stock.get(g, 0.0) or 0.0) * 0.5)
        u_price = max(1, int(econ.price_d(econ_st, cap_cid, g)))
        buy_u = min(need_u, avail_u, cap_wk, max(0, int(_treasury_of(conn, tid, title) * 0.05)) // u_price)
        if buy_u <= 0:
            continue
        cost_d = buy_u * u_price
        _dues = _mt.market_dues(cost_d, _mt.charter_mult(econ_st, cap_cid)) if _ctid else 0
        paid = _mt.folk_sell(conn, econ_st, cap_cid, _ctid, cost_d, _dues, (purse.TITLE, tid),
                             key=f"cellar_stock|{tid}|{week}|{g}", day_ord=day,
                             why=f"Steward's cellar purchase ({ec.good_name(g)})")
        took = econ.take(econ_st, cap_cid, g, paid // u_price) if paid >= u_price else 0.0
        if took > 0:
            econ.barn_give(econ_st, fort_id, g, took, conn=conn)
            if "gold" in title:
                title["gold"] = max(0, int(title["gold"]) - (paid - (_dues if _ctid == tid else 0)))
            bought[g], total_paid = round(took, 2), total_paid + paid
    if not bought:
        return None
    state.setdefault("cellar_stock_week", {})[tid] = week
    return {"ok": True, "fort_id": fort_id, "source_cid": cap_cid, "bought": bought, "paid_d": total_paid}


def week_focus(conn, state, title, ctx):
    """Run the steward's weekly focus action ('trade' or 'stores') once per
    holder on the holder's TOP title, acting on its capital county and seat
    fort."""
    flags, tidings = {}, []
    if isinstance((ctx or {}).get("econ"), dict):
        pol = policy_of(state, title["id"])
        st_buy = None
        if pol.get("focus") == "trade":
            tr = _week_focus_trade(conn, state, title, ctx)
            if tr and tr.get("ok"):
                flags["focus_trade"] = tr
                tidings.append(
                    f"The steward has sponsored a {ec.good_name(tr['good'])} train "
                    f"for {fm.fmt_lsd(int(tr.get('stake_d') or 0))}.")
        elif pol.get("focus") == "stores":
            st_buy = _week_focus_stores(conn, state, title, ctx)
            if st_buy and st_buy.get("ok"):
                flags["focus_stores"] = st_buy
                tidings.append(
                    f"The steward has bought {int(st_buy['units'])} sacks of grain "
                    f"into the barn for {fm.fmt_lsd(int(st_buy['paid_d']))}.")
        if not (st_buy and st_buy.get("ok")):
            cel = _week_stock_cellar(conn, state, title, ctx)
            if cel and cel.get("ok"):
                flags["cellar_stock"] = cel
    return {"lines": [], "gold_delta": 0, "stmts": [], "flags": flags,
            "tidings": tidings}


def week_step(conn, state, title, ctx):
    """Lift a season-old tallage grievance off the county line. Focus actions
    run once per holder in week_focus, not per Count title here."""
    day = int(ctx["day_ord"])
    for county in sorted(ctx.get("county_ids") or []):
        stash = ((ctx.get("county_blobs") or {}).get(county) or {}).get("tallage_prev")
        if not stash or day < int(stash.get("until", 0)):
            continue
        row = _one(conn, "MATCH (c:LocationNode {id: $c}) RETURN c.blob",
                   {"c": county})
        try:
            blob = json.loads(row[0]) if row and row[0] else None
        except Exception:
            blob = None
        if not isinstance(blob, dict) or "tallage_prev" not in blob:
            continue
        prev = blob.pop("tallage_prev")
        # A WRITER's check, not a reader's: readers of the county's trouble
        # ask opening_hook.live_issue; this only asks whether the line we
        # wrote still stands before putting the old one back.
        if blob["issue"] == TALLAGE_LINE if "issue" in blob else False:
            for k in ("issue", "issue_plain"):
                if prev.get(k) is None:
                    blob.pop(k, None)
                else:
                    blob[k] = prev[k]
        conn.execute("MATCH (c:LocationNode {id: $c}) SET c.blob = $b",
                     {"c": county, "b": json.dumps(blob)})
        ctx["county_blobs"][county].clear()
        ctx["county_blobs"][county].update(blob)
    return {"lines": [], "gold_delta": 0, "stmts": [], "flags": {},
            "tidings": []}


# ---------------------------------------------------------------------------
# consume_flags — the thieving county reaches the moot (daily pass, after the
# month commits; may use the deed and justice doors)
# ---------------------------------------------------------------------------

def _county_commoners(conn, county, day_ord):
    """Adult commoners whose HOME is in the county — a durable column, so the
    pick is the same on a daily pass and on a long jump."""
    ids = [county] + [r[0] for r in _rows(
        conn, "MATCH (co:LocationNode {id: $c})-[:CONTAINS*1..3]->"
              "(l:LocationNode) RETURN DISTINCT l.id ORDER BY l.id",
        {"c": county})]
    today = datetime.date.fromordinal(int(day_ord))
    out = []
    for cid, dob, is_player in _rows(
            conn, "MATCH (c:Character) WHERE c.home_id IN $ids "
                  "AND NOT coalesce(c.is_dead, false) "
                  "AND NOT coalesce(c.is_noble, false) "
                  "RETURN c.id, c.dob, 'Player' IN c.roles ORDER BY c.id",
            {"ids": ids}):
        if is_player:
            continue
        if dob:
            age = today.year - dob.year - ((today.month, today.day)
                                           < (dob.month, dob.day))
            if age < 16:
                continue
        out.append(cid)
    return out


def _unrest_theft(conn, county, mkey, day_ord):
    """ONE theft deed and its case for a thieving county this month: a keyed
    commoner of the county took from the lord's stores, no witnesses; the
    reeves bring him to the lord's moot. Vacant counties (no living lord)
    skip minting so no orphan grievance sits untried."""
    from db import deeds, justice_engine as je
    lord = _one(conn, "MATCH (t:TitleNode {tier: 'Count'})-[:CAPITAL_LOCATION]->"
                      "(c:LocationNode {id: $c}) MATCH (h:Character)-"
                      "[:HOLDS_TITLE]->(t) WHERE NOT coalesce(h.is_dead, false) "
                      "RETURN h.id ORDER BY h.id LIMIT 1",
                {"c": county})
    lord = lord[0] if lord else ""
    if not lord:
        return None
    thieves = _county_commoners(conn, county, day_ord)
    if not thieves:
        return None
    thief = thieves[int(_h01(f"unrest_thief|{county}|{mkey}") * len(thieves))]
    minute = (int(day_ord) - 1) * 1440 + 19 * 60 + int(
        _h01(f"unrest_thief|{county}|{mkey}|min") * 600)
    did = deeds.record(conn, "theft", thief, victim_id=lord, county_id=county,
                       minute=minute, origin="overnight",
                       deed_id=f"deed_theft_unrest_{county}_{mkey}")
    if not did:
        return None
    case = je.mint_case(conn, f"unrest_{county}_{mkey}", "theft", thief,
                        accuser_id=lord, victim_id=lord, county_id=county,
                        minted_minute=minute, deed_id=did, state="accused")
    return {"county": county, "thief": thief, "deed": did, "case": case}


def consume_flags(conn, state, day_ord):
    """Drain the thieving-county queue: one deed and one case per county per
    month (cursor state["unrest_crime_done"]). A county with no commoner of
    its own is marked done without a case. A failed mint stays queued and is
    retried tomorrow. Does not save state — the daily pass does."""
    done = state.setdefault("unrest_crime_done", {})
    queue = state.setdefault("unrest_crime_q", {})
    out = []
    for county, mkey in sorted(queue.items()):
        if done.get(county) != mkey:
            try:
                res = _unrest_theft(conn, county, mkey, day_ord)
            except Exception as exc:
                print(f"[finance_policy] unrest theft skipped: {exc}")
                continue
            done[county] = mkey
            if res:
                out.append(res)
        queue.pop(county, None)
    return out


# ---------------------------------------------------------------------------
# Tallage — an act of the lord (or a carried motion)
# ---------------------------------------------------------------------------

def _realm_counties(conn, title_id):
    """{county_id: Count title id} for a title's realm: the title itself when
    it is a Count, and every Count among its de facto vassals, down."""
    out, seen, stack = {}, set(), [title_id]
    while stack:
        t = stack.pop()
        if t in seen:
            continue
        seen.add(t)
        row = _one(conn, "MATCH (t:TitleNode {id: $t}) OPTIONAL MATCH "
                         "(t)-[:CAPITAL_LOCATION]->(c:LocationNode) "
                         "RETURN t.tier, c.id", {"t": t})
        if row and row[0] == "Count" and row[1]:
            out[row[1]] = t
        stack += [r[0] for r in _rows(
            conn, "MATCH (v:TitleNode)-[:DE_FACTO_VASSAL_OF]->"
                  "(t:TitleNode {id: $t}) RETURN v.id ORDER BY v.id",
            {"t": t})]
    return out


def _coin_month(conn, state, county, ctitle, day_ord):
    """One month's coin render of a county, the way finance_engine does it:
    its own pure _render_month over the same county row _bulk_world reads."""
    from db import finance_engine as fe
    drow = {"county": county, "blob": None, "Settlement": 0, "Village": 0}
    for blob, stype, n in _rows(
            conn, "MATCH (cap:LocationNode {id: $c}) OPTIONAL MATCH "
                  "(cap)-[:CONTAINS]->(s:LocationNode) "
                  "RETURN cap.blob, s.type, count(s)", {"c": county}):
        drow["blob"] = blob
        if stype in ("Settlement", "Village"):
            drow[stype] += int(n)
    d = datetime.date.fromordinal(int(day_ord))
    stw = focus_steward_stat(
        state, ctitle,
        int(((state.get("steward") or {}).get(ctitle) or {}).get("stw") or 8))
    rate = (state.get("tax") or {}).get(ctitle, "customary")
    try:       # the steward's survey (v2.19 P3) stands in the county blob: a tallage is a month of THAT render
        sm = float((json.loads(drow["blob"]) or {}).get("survey_mult") or 1.0) if drow.get("blob") else 1.0
    except Exception:
        sm = 1.0
    return fe._render_month(ctitle, drow, d.year, d.month, rate, stw, survey_mult=sm)[1]


def tallage(conn, pid, title_id, county_id):
    """A one-off levy: a month's coin render, once per county per 180 days,
    only from a county below 40 unrest. +15 unrest, and the county line
    becomes the tallage for a season. Returns {ok, reason, taken_d}."""
    from db import finance_engine as fe, purse
    realm = _realm_counties(conn, title_id) if _held(conn, pid, title_id) else {}
    ctitle = realm.get(county_id)
    if not ctitle:
        return {"ok": False, "reason": "that county is not yours to levy",
                "taken_d": 0}
    state = fe._load_state(conn)
    day = purse._today_ord(conn)
    last = (state.get("tallaged") or {}).get(county_id)
    if last is not None and day - int(last) < TALLAGE_COOLDOWN_D:
        return {"ok": False, "reason": "the county was levied too lately",
                "taken_d": 0}
    unrest = int((state.get("unrest") or {}).get(ctitle, 0))
    if unrest >= TALLAGE_UNREST_MAX:
        return {"ok": False, "reason": "the county is too restless to be asked",
                "taken_d": 0}
    amount = _coin_month(conn, state, county_id, ctitle, day)
    # The commons pay it (review-fix B1, user 10-25): the tallage was coin made from nothing; now
    # the reeves take it from the county's folk_d, as much as the hearths hold and no more. What
    # they cannot pay is not taken, and that want is poverty on the folk's own ladder.
    taken = purse.transfer(conn, (purse.FOLK, county_id), ("title", ctitle), amount,
                           "The tallage, hearth by hearth", partial=True,
                           key=f"tallage|{county_id}")
    if taken <= 0:
        return {"ok": False, "reason": "there is nothing to be had",
                "taken_d": 0}
    short = max(0, int(amount) - int(taken))
    poverty = 0
    if short:
        from db import econ_step
        poverty = econ_step.poverty_unrest({"bill_d": amount, "short_d": short})
    state.setdefault("tallaged", {})[county_id] = day
    state.setdefault("unrest", {})[ctitle] = min(100, unrest + TALLAGE_UNREST + poverty)
    fe._save_state(conn, state)
    row = _one(conn, "MATCH (c:LocationNode {id: $c}) RETURN c.blob",
               {"c": county_id})
    try:
        blob = json.loads(row[0]) if row and row[0] else {}
    except Exception:
        blob = {}
    if isinstance(blob, dict):
        # Stash what the line was so week_step can put it back (a levy on top
        # of a standing levy keeps the ORIGINAL stash — the tallage line is
        # never the line to restore); set only the two keys
        # opening_hook.live_issue reads.
        # The stash is a writer's copy of the raw keys (readers ask live_issue).
        prev = blob.get("tallage_prev") or {k: blob[k] for k in ("issue", "issue_plain")
                                            if k in blob}
        blob["tallage_prev"] = {**prev, "until": day + TALLAGE_ISSUE_D}
        blob["issue"] = blob["issue_plain"] = TALLAGE_LINE
        conn.execute("MATCH (c:LocationNode {id: $c}) SET c.blob = $b",
                     {"c": county_id, "b": json.dumps(blob)})
    # asked_d / short_d: what the reeves asked and what the hearths could not give (the book's note)
    return {"ok": True, "reason": "", "taken_d": int(taken), "asked_d": int(amount),
            "short_d": int(short)}


# ---------------------------------------------------------------------------
# The survey (scarcity v2.19 P3, plan A / Revision 1 item 2)
# ---------------------------------------------------------------------------
# Every SURVEY_BASE_M months (two years; v2.19 G: richer counties make richer lords, so the first survey
# comes after about a year), per county, the lord's steward reassesses the customary render against the
# commons' MEANS: how many months of the county's land render their standing purse holds and what they
# took in over the last year, each against the realm's median (F4 / R4: measured against the land, never
# per head, so a dying county is not read as richer). The base is the county's ASSESSED land render (the
# survey multiplier in it, so the assessment settles where it meets the commons' means instead of
# ratcheting) and NEVER the worked-land decay (a county emptied by death must not read as rich). The multiplier lives in the county's own blob
# (blob["survey_mult"], default 1.0) and scales the NON-MINE base only
# (finance_engine._render_base_surveyed). It moves by how far off the assessment stands, up to a factor
# of SURVEY_STEP_MAX a survey (a rate and not an outcome cap), so the render lags the commons' fortunes.
# A greedy or harsh lord surveys every year and reads high; a just lord every three, and fairly.
SURVEY_BASE_M = 24            # months between a county's surveys under an ordinary lord (and the player's steward)
SURVEY_EARLY_M = 12           # a greedy / harsh lord surveys this many months sooner
SURVEY_LATE_M = 12            # a just lord, this many later
SURVEY_GREED_AT = 30          # greed at or over this, or honour at or under -SURVEY_GREED_AT, is greedy / harsh
SURVEY_JUST_AT = 30           # honour at or over this (and greed under 10) is just
SURVEY_STEP_MAX = 1.5         # the most a survey moves the multiplier: up x1.5, or down to x1/1.5 (the step follows how far
                              # off the old assessment stands, up to this)
SURVEY_FLOOR = 0.25           # the multiplier never reaches nothing
SURVEY_MIN_RING = 6           # months of the folk's inflows a steward wants before he will assess
SURVEY_GREED_BIAS = 0.15      # a lord's reading: x (1 + 0.15 greed/100 - 0.10 honour/100)
SURVEY_HONOUR_BIAS = 0.10
SURVEY_RING = 12              # months kept of the folk's inflows (econ county c["folk_in_12m"])
SURVEY_LINE = {"up": "The steward's survey found the commons grown richer than the old reckoning; "
                     "the customary render stands raised.",
               "down": "The steward's survey found the commons poorer than the old reckoning; "
                       "the customary render stands eased.",
               "same": "The steward's survey found the commons much as the old reckoning had them."}
SURVEY_SAME_BAND = 0.02       # a change under this share reads as 'much as before' in the book


def survey_months(vals=None):
    """Months between a county's surveys for a lord of `vals` (his AI values; None = a plain interval,
    the player's steward). Greedy or harsh lords come sooner, just ones later."""
    base = SURVEY_BASE_M
    if not vals:
        return base
    greed, honour = int(vals.get("greed", 0)), int(vals.get("honour", 0))
    if greed >= SURVEY_GREED_AT or honour <= -SURVEY_GREED_AT:
        return base - SURVEY_EARLY_M
    if honour >= SURVEY_JUST_AT and greed < 10:
        return base + SURVEY_LATE_M
    return base


SURVEY_INTERVALS = (SURVEY_BASE_M - SURVEY_EARLY_M, SURVEY_BASE_M, SURVEY_BASE_M + SURVEY_LATE_M)
# (the three intervals survey_months can return: the month only reads a lord's temper when a county
# is due under one of them)


def survey_due(county, m_idx, interval_m, blob, mkey, ordered=False):
    """Is `county`'s survey due in month index `m_idx` (year x 12 + month)? Keyed: each county has its
    own phase in its interval, so the realm is not surveyed at once. An ordered survey (the player's
    envelope, state["survey_order"]) is due now. A month already surveyed (blob["survey_last"]) is
    never surveyed twice (a replay)."""
    if (blob or {}).get("survey_last") == mkey:
        return False
    if ordered:
        return True
    n = max(1, int(interval_m))
    return (int(m_idx) + zlib.crc32(f"survey|{county}".encode()) % n) % n == 0


def _median(xs):
    xs = sorted(xs)
    if not xs:
        return 0.0
    mid = len(xs) // 2
    return float(xs[mid]) if len(xs) % 2 else (xs[mid - 1] + xs[mid]) / 2.0


def folk_means(econ_counties, county, land_base_d=1.0):
    """(standing purse in months of land render, mean monthly inflow in months of land render, months of
    record) of `county`'s commons, from the econ record: folk_d and the ring c["folk_in_12m"], each over
    max(1.0, land_base_d) (F4 / R4: measured against the land base, never per head)."""
    c = (econ_counties or {}).get(county)
    if not isinstance(c, dict):
        return 0.0, 0.0, 0
    base = max(1.0, float(land_base_d or 0.0))
    ring = [int(x) for x in (c.get("folk_in_12m") or ())]
    flow = (sum(ring) / float(len(ring))) if ring else 0.0
    return (int(c.get("folk_d") or 0) / base,
            flow / base, len(ring))


def survey_refs(econ_counties, bases):
    """The realm's medians the survey measures a county against: (standing months of render, inflow
    cover in months of render) over every county with a record, where `bases` is {county: its land
    render base} (pure math the caller reads once) and each ratio is measured over max(1.0, base)."""
    stand, cover = [], []
    for county, base in sorted((bases or {}).items()):
        sp, flow, n = folk_means(econ_counties, county, base)
        if n < SURVEY_MIN_RING:
            continue
        stand.append(sp)
        cover.append(flow)
    return _median(stand), _median(cover)


def survey_step(cur_mult, county, econ_counties, base_eff, refs, vals=None):
    """The multiplier after the survey of `county`: (new, info). The county's standing purse and its
    mean monthly inflow, each in months of its land render (`base_eff`) and over the realm's median,
    their geometric mean read through the lord's temper (a greedy lord reads high, a just one fair),
    and the multiplier moves toward it by that factor, at most x SURVEY_STEP_MAX up or down to
    x 1 / SURVEY_STEP_MAX (a county far off its assessment steps far; one near it, little). None when
    the steward has too little record to assess (a young ring) or the realm has no median yet."""
    sp, flow, n = folk_means(econ_counties, county, base_eff)
    ref_sp, ref_cover = refs
    if n < SURVEY_MIN_RING or ref_sp <= 0 or ref_cover <= 0:
        return None
    s1 = sp / ref_sp
    s2 = flow / ref_cover
    g = math.sqrt(max(1e-6, s1) * max(1e-6, s2))
    v = vals or {}
    bias = (1.0 + SURVEY_GREED_BIAS * int(v.get("greed", 0)) / 100.0
            - SURVEY_HONOUR_BIAS * int(v.get("honour", 0)) / 100.0)
    f = max(1.0 / SURVEY_STEP_MAX, min(SURVEY_STEP_MAX, g * bias))
    new = max(SURVEY_FLOOR, float(cur_mult) * f)
    return round(new, 4), {"from": round(float(cur_mult), 4), "to": round(new, 4),
                           "standing_x": round(s1, 3), "cover_x": round(s2, 3), "ring": n}


def survey_line(info):
    """The player's book line for a survey (fixed narration)."""
    if not info:
        return ""
    frm, to = float(info["from"]), float(info["to"])
    if abs(to - frm) <= SURVEY_SAME_BAND * max(frm, 1e-6):
        return SURVEY_LINE["same"]
    return SURVEY_LINE["up" if to > frm else "down"]


SURVEY_REFUSAL = {"ordered": "The steward already has the order to survey that county.",
                  "cooldown": "That county was surveyed too lately for the steward to survey it again."}


def _month_idx(mkey):
    """year x 12 + month of a "YYYY-MM" month key, or None."""
    try:
        y, m = str(mkey).split("-")[:2]
        return int(y) * 12 + int(m)
    except Exception:
        return None


def _survey_status(state, blob, county, day):
    """Whether the player may order a survey of `county` now: {ordered, available, reason}. One order
    stands until it is carried out, and none within the shortest survey interval of the last survey (a
    steward's reassessment moves the render up to x SURVEY_STEP_MAX, so ordering one a month would compound it
    at the player's wish: the interval is the rate, not a cap on the outcome). `blob` is the county's own
    (its `survey_last` month key); `day` the day ordinal."""
    ordered = bool((state.get("survey_order") or {}).get(county))
    reason = ""
    if ordered:
        reason = "ordered"
    else:
        last = _month_idx((blob or {}).get("survey_last"))
        if last is not None:
            d = datetime.date.fromordinal(int(day))
            gone = d.year * 12 + d.month - last
            if gone < min(SURVEY_INTERVALS):
                reason = "cooldown"
    return {"ordered": ordered, "available": not reason, "reason": reason}


def _survey_blobs(conn, counties):
    """{county: its blob dict} in one read (the survey's last month key lives in it)."""
    out = {}
    ids = sorted(c for c in counties if c)
    if not ids:
        return out
    for cid, blob in _rows(conn, "MATCH (l:LocationNode) WHERE l.id IN $ids RETURN l.id, l.blob ORDER BY l.id",
                           {"ids": ids}):
        try:
            out[cid] = json.loads(blob) if blob else {}
        except Exception:
            out[cid] = {}
    return out


def order_survey(conn, pid, title_id, county_id):
    """The player orders his steward to survey `county_id` at the next account (an envelope: it only
    sets the order; the survey itself runs in the month's render, with the month's means). One order
    a county stands until it is carried out, and a county surveyed within the shortest survey interval
    is not surveyed again (the view's `survey` says which, for the chip). Returns {ok, reason}."""
    from db import finance_engine as fe, purse
    realm = _realm_counties(conn, title_id) if _held(conn, pid, title_id) else {}
    if county_id not in realm:
        return {"ok": False, "reason": "that county is not yours to survey"}
    state = fe._load_state(conn)
    st = _survey_status(state, _survey_blobs(conn, [county_id]).get(county_id), county_id,
                        purse._today_ord(conn))
    if not st["available"]:
        return {"ok": False, "reason": SURVEY_REFUSAL[st["reason"]]}
    state.setdefault("survey_order", {})[county_id] = True
    fe._save_state(conn, state)
    return {"ok": True, "reason": ""}


# ---------------------------------------------------------------------------
# An NPC lord's tallage (scarcity v2.19 P3, Revision 1 item 3)
# ---------------------------------------------------------------------------
# A ruler whose chest runs under his reserve lays the tallage on the richest of his counties' folk
# (by temperament). It is struck IN MEMORY inside the month, through the month's own `taken` tally
# (finance_engine._folk_take), so it respects what the render already took and the debit rides the
# month's post-commit apply; it is NEVER `tallage()` from inside the month (that loads and saves the
# finance state and the folk's purse itself, and the pass's own save would erase it).
NPC_TALLAGE_P = 0.20          # the base monthly chance a short lord lays it
NPC_TALLAGE_GREED_DIV = 250.0  # + greed / 250 ...
NPC_TALLAGE_HONOUR_DIV = 400.0  # ... - honour / 400, - compassion / 400 (axes -100..100)
NPC_TALLAGE_P_MIN, NPC_TALLAGE_P_MAX = 0.02, 0.6


def npc_tallage_p(vals):
    """A short lord's monthly chance of laying a tallage, from his temper (greedy more, just and
    compassionate less)."""
    v = vals or {}
    p = (NPC_TALLAGE_P + int(v.get("greed", 0)) / NPC_TALLAGE_GREED_DIV
         - int(v.get("honour", 0)) / NPC_TALLAGE_HONOUR_DIV
         - int(v.get("compassion", 0)) / NPC_TALLAGE_HONOUR_DIV)
    return max(NPC_TALLAGE_P_MIN, min(NPC_TALLAGE_P_MAX, p))


def npc_tallage(econ, folk_taken, state, county, ctitle, ask, day):
    """Lay a tallage of `ask` pence on `county`'s folk, in memory. -> (taken, short): what the
    commons could pay (through finance_engine._folk_take, which notes it in `folk_taken`) and what
    they could not. The caller credits `taken` to the lord's title, adds the unrest returned by
    `npc_tallage_unrest` and notes the day. (0, 0) when the county was levied too lately or is too
    restless to be asked."""
    from db import finance_engine as fe
    last = (state.get("tallaged") or {}).get(county)
    if last is not None and int(day) - int(last) < TALLAGE_COOLDOWN_D:
        return 0, 0
    if int((state.get("unrest") or {}).get(ctitle, 0)) >= TALLAGE_UNREST_MAX:
        return 0, 0
    ask = int(ask)
    if ask <= 0:
        return 0, 0
    taken = fe._folk_take(econ, folk_taken, county, ask)
    state.setdefault("tallaged", {})[county] = int(day)
    return taken, max(0, ask - taken)


def npc_tallage_unrest(ask, short):
    """The unrest a tallage adds to the county's Count title: TALLAGE_UNREST, plus the folk's own
    poverty ladder for what they could not pay."""
    poverty = 0
    if short > 0:
        from db import econ_step
        poverty = econ_step.poverty_unrest({"bill_d": int(ask), "short_d": int(short)})
    return TALLAGE_UNREST + poverty


def _tallage_status(state, ctitle, county, day):
    last = (state.get("tallaged") or {}).get(county)
    wait = max(0, TALLAGE_COOLDOWN_D - (day - int(last))) if last is not None else 0
    unrest = int((state.get("unrest") or {}).get(ctitle, 0))
    reason = ("cooldown" if wait else
              "unrest" if unrest >= TALLAGE_UNREST_MAX else "")
    return {"available": not reason, "reason": reason, "days_left": wait,
            "unrest": unrest}


# ---------------------------------------------------------------------------
# Officers' standing asks (the skip-mode hook)
# ---------------------------------------------------------------------------

BANDITRY_ASK_AT = 40
UNREST_ALMS_AT = 50
MARSHAL_RAISE_MONTHS = 6


def officer_goals(state, title, ctx, works_goal):
    """What the officers want to achieve in a span, as council motions the
    orchestrator stores in state["officer_goals"][title_id]. `works_goal` is
    the works module's pick ({kind, args, why}) or None."""
    tid = title["id"]
    goals = []
    if works_goal:
        goals.append({"officer": "steward",
                      "kind": works_goal.get("kind", "start_work"),
                      "args": dict(works_goal.get("args") or {}),
                      "why": works_goal.get("why", "works")})
    ctitles = _county_titles(tid, ctx)
    counties = sorted(ctx.get("county_ids") or [])
    worst_unrest = max([_unrest_of(state, ctitles, c) for c in counties] or [0])
    if worst_unrest >= UNREST_ALMS_AT and policy_of(state, tid)["alms"] != "open":
        goals.append({"officer": "steward", "kind": "set_policy",
                      "args": {"alms": "open"}, "why": "unrest"})
    blobs = ctx.get("county_blobs") or {}
    bandit = {c: int((blobs.get(c) or {}).get("banditry") or 0) for c in counties}
    worst = max(bandit, key=lambda c: (bandit[c], c)) if bandit else None
    mil = (state.get("military") or {}).get(tid) or {}
    if worst is not None and bandit[worst] >= BANDITRY_ASK_AT:
        from db import finance_military as fmil
        treasury = int(ctx.get("treasury", ctx.get("treasury_start", title.get("gold", 0))) or 0)
        # No cap (Knights II K1): the coin is the limit - the chest must carry
        # the WHOLE hall plus one more knight for MARSHAL_RAISE_MONTHS, so a
        # Marshal facing standing banditry does not raise knights without end.
        knights_after = int(mil.get("retinue", 0) or 0) + 1
        if treasury >= MARSHAL_RAISE_MONTHS * knights_after * int(fmil.RETINUE_WAGE):
            goals.append({"officer": "marshal", "kind": "raise_retinue",
                          "args": {"by": 1}, "why": "banditry"})
        goals.append({"officer": "marshal", "kind": "patrol_road",
                      "args": {"county_id": worst}, "why": "banditry"})
    if ctx.get("hostile_neighbour") and int(mil.get("walls", 0)) == 0:
        goals.append({"officer": "marshal", "kind": "start_work",
                      "args": {"key": "walls"}, "why": "hostile_neighbour"})
    return goals


# ---------------------------------------------------------------------------
# The Economy book's page
# ---------------------------------------------------------------------------

def view(conn, state, title, ctx=None):
    """What the Economy book shows for this area. The band needs the month's
    expenses estimate: ctx["expenses_est"] or title["expenses_est"]; without
    one the band is None."""
    from db import purse
    ctx = ctx or {}
    tid = title["id"]
    exp = ctx.get("expenses_est", title.get("expenses_est"))
    band = (treasury_band(title.get("gold", 0), exp) if exp is not None else None)
    day = int(ctx["day_ord"]) if ctx.get("day_ord") else purse._today_ord(conn)
    realm = _realm_counties(conn, tid)
    _sb = _survey_blobs(conn, realm)
    return {
        "title_id": tid,
        "policy": policy_of(state, tid, conn=conn),
        "policy_next": _next_shown(state, tid, conn=conn),
        "renown": int((state.get("renown") or {}).get(tid, 0)),
        "band": band,
        "band_fact": band_facts(band) if band else "",
        "officer_goals": list((state.get("officer_goals") or {}).get(tid) or []),
        "tallage": {c: _tallage_status(state, ct, c, day)
                    for c, ct in sorted(realm.items())},
        # the steward's survey, per county: {ordered, available, reason ('ordered' | 'cooldown' | '')}
        "survey": {c: _survey_status(state, _sb.get(c), c, day) for c in sorted(realm)},
    }
