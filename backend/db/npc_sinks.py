"""
npc_sinks - the NPC ruler's discretionary spending: feasts, wedding tiers, dowries
and church endowments (scarcity P4, plan v2.6 / v2.10 "NPC rulers do all of it").

Called ONCE a month from finance_sweep.after_commit (the chests are committed by
then, so every coin moves through purse.transfer and shows on a ledger): `month`.
`wedding_tier` is asked by feasts.on_wedding on the day, and `choose_dowry` by
matches.ai_month when an AI house names a dowry in its offer.

HE NEVER SPENDS BELOW HIS RESERVE: `spendable` = his pooled chest - ruler_ai.reserve_of
(his temper's months of income, and the war chest). A feast takes at most
FEAST_BUDGET_SHARE of it, an endowment ENDOW_BUDGET_SHARE, a wedding
WEDDING_BUDGET_SHARE (a wedding is never refused outright: the floor is the modest
tier if the chest and the store can physically meet it - a bride's house is not
disgraced by its own thrift, only judged by it). A ruler in debt or in
receivership holds nothing.

TEMPERAMENT (temperament.values_of, -100..100): the open-handed (low greed), the
gregarious and the ambitious (proud) feast more and a tier higher; the grasping and the
rational (temperate) less and a tier lower. Zeal makes the endowments. A county that
is hungry stops a compassionate ruler's feast.

Everything is a keyed roll (h01 over ruler and month) so the balance sim is
repeatable, and the monthly cursor in finance_state["sinks"]["month"] makes a replayed
month a no-op. Each deed is logged in npc_ai_log (kind "sinks", what feast | wedding | dowry | endow)
and tallied in finance_state["sinks"]["tally"] for the balance harness.
"""
import zlib

from db import feasts
from db import econ_catalog as ec

# --- feasts ------------------------------------------------------------------
FEAST_P_BASE, FEAST_P_SPAN = 0.07, 0.07       # a month's keyed chance of a feast: 7 % +- 7 % by temper
FEAST_P_HOLY = 0.20                           # ... and this much more in a month with a major holy day of his faith
FEAST_P_MIN, FEAST_P_MAX = 0.01, 0.40
FEAST_BUDGET_SHARE = 0.5                      # of his spendable chest, one feast
FEAST_UP_AT = 0.35                            # inclination above this: a tier above his rank's expectation
FEAST_DOWN_AT = -0.35                         # ... below this: a tier under
FEAST_RICH_MONTHS = 6                         # spendable over this many months of income: a tier up
HUNGRY_COMPASSION = -10                       # a ruler whose compassion is above this holds no feast in a hungry county

# --- weddings ----------------------------------------------------------------
WEDDING_BUDGET_SHARE = 0.6
WEDDING_UP = 1                                # a wedding is held a tier above his rank's custom, if he can

# --- dowries -----------------------------------------------------------------
DOWRY_OFFER_RICH = 1.15                       # offered x this to a house that outranks his
DOWRY_SPAN = 0.4                              # the temper's swing around the expected dowry
DOWRY_ROUND = 10

# --- endowments --------------------------------------------------------------
ENDOW_P_BASE, ENDOW_P_ZEAL = 0.004, 0.04      # a month's chance: 0.4 % + 4 % x zeal / 100 (never below the base)
ENDOW_BUDGET_SHARE = 0.5
ENDOW_CHAPEL_ZEAL, ENDOW_GLEBE_ZEAL = 0, 40   # zeal at which he gives a chapel / a glebe, not a bell


def h01(key):
    return (zlib.crc32(str(key).encode()) % 100_000) / 100_000.0


def _clamp(x, lo, hi):
    return max(lo, min(hi, x))


def inclination(vals):
    """-1..1: the open-handed, gregarious and ambitious feast, the grasping and the
    level-headed hold back (user rule: generous / proud / gregarious more, greedy /
    temperate less)."""
    return _clamp((vals.get("sociability", 0) - vals.get("greed", 0)
                   + 0.5 * vals.get("ambition", 0) - 0.5 * vals.get("rationality", 0)) / 200.0,
                  -1.0, 1.0)


def _income(state, h):
    rec = ((((state or {}).get("ruler_ai") or {}).get("rulers") or {}).get(h.get("top") or "") or {})
    intake = [int(x) for x in (rec.get("intake") or [])]
    return max(0, intake[-1]) if intake else feasts.income_estimate(h, state)


def _reserve(vals, state, h, strength=0):
    from db import ruler_ai
    return ruler_ai.reserve_of(vals, _income(state, h), 0,
                               ruler_ai.war_chest_of(strength, ruler_ai.chest_goal_of(state, h.get("top") or "")))


def _pick_tier(conn, h, want_i, occasion, budget, *, econ_st, fin, day, guests, kind="feast",
               floor_modest=False):
    """The highest tier at or under index `want_i` that the chest and the store can
    meet and whose total cost is at most `budget` ('' when none; with
    `floor_modest` the modest tier if it is physically possible, whatever the budget)."""
    for i in range(_clamp(int(want_i), 0, len(feasts.TIERS) - 1), -1, -1):
        t = feasts.tier_name(i)
        q = feasts.quote(conn, h, t, occasion, econ_st=econ_st, fin_state=fin, day=day,
                         guests=guests, kind=kind)
        if not q["ok"]:
            continue
        if q["total_d"] <= budget or (floor_modest and i == 0):
            return t
    return ""


def wedding_tier(conn, fin, h, econ_st, day):
    """The tier an NPC host keeps a wedding at (feasts.on_wedding asks): his rank's
    custom, a tier up if he is open-handed, a tier down if grasping, a tier up again
    for a wedding if he can bear it, downgraded to what his means allow - never
    below modest when the chest and the store can meet that."""
    from db import temperament
    vals = temperament.values_of(conn, h["cid"])
    exp = feasts.expected_tier(h["rank"])
    inc = inclination(vals)
    want = exp + (1 if inc > FEAST_UP_AT else 0) - (1 if inc < FEAST_DOWN_AT else 0) + WEDDING_UP
    spendable = max(0, int(h.get("chest_d", 0)) - _reserve(vals, fin, h))
    guests = feasts.fort_souls(conn, feasts.seat_fort(conn, h), exclude=(h["cid"],))
    return _pick_tier(conn, h, want, "wedding", WEDDING_BUDGET_SHARE * spendable,
                      econ_st=econ_st, fin=fin, day=day, guests=guests, kind="wedding",
                      floor_modest=True)


def choose_dowry(conn, fin, sender, receiver, ours, theirs, matrilineal, decider=None):
    """The dowry an AI house names in its offer: the expected dowry (the paying house's
    months of income) swung by his temper - the open, gregarious and ambitious give
    more, the grasping ask more - raised a little to a house that outranks his, and
    capped at DOWRY_PLAYER_ASK_CAP of what the paying house holds, so he asks nothing
    his match could not pay. -> pence (0 for a pair with no sides). `decider`: whose temper
    names it when the sender is a child lord's realm (his regent's, regency_rule)."""
    from db import temperament
    t = feasts.dowry_terms(conn, sender, receiver, ours, theirs, matrilineal, 0, fin)
    if not t:
        return 0
    vals = temperament.values_of(conn, decider or sender)
    exp = int(t["expected_d"])
    if t["payer"] == sender:
        swing = (vals.get("sociability", 0) + vals.get("ambition", 0) - vals.get("greed", 0)) / 300.0
        d = exp * (1.0 + DOWRY_SPAN * swing)
        hs, hr = feasts.house_of(conn, sender), feasts.house_of(conn, receiver)
        if feasts._TIER_ORDER.get(hr["rank"], 0) > feasts._TIER_ORDER.get(hs["rank"], 0):
            d *= DOWRY_OFFER_RICH
    else:
        d = exp * (1.0 + DOWRY_SPAN * (vals.get("greed", 0) - vals.get("sociability", 0)) / 200.0)
    d = min(d, feasts.DOWRY_PLAYER_ASK_CAP * int(t["payer_chest_d"]))
    d = int(max(0, d) // DOWRY_ROUND * DOWRY_ROUND)
    return d


def _faith_festivals(conn, holder, month, cache):
    """The major holy days of the ruler's faith in `month` ([] when none)."""
    from db import religion, religion_catalog as catalog
    rid, _n = religion.religion_of(conn, holder)
    if not rid:
        return []
    key = (catalog.resolve_id(rid), month)
    if key not in cache:
        try:
            fs = catalog.get(key[0])["holy_days"].get("festivals", [])
        except Exception:
            fs = []
        cache[key] = [f for f in fs if f.get("month") == month and f.get("tier") == "major"]
    return cache[key]


def month(conn, fe, state, title_list, d, d_ord, econ_st=None):
    """The month's discretionary spending of every NPC ruler. Returns the number of
    things done (feasts + endowments). Monotonic in finance_state["sinks"]["month"]."""
    from db import econ as _econ, npc_debt, temperament
    from db import finance_model as fm
    if feasts.SINKS_OFF:
        return 0
    sk = feasts.sinks_state(state)
    mkey = d.year * 12 + d.month
    if int(sk.get("month") or 0) >= mkey:
        return 0
    sk["month"] = mkey
    try:
        feasts.wedding_notices(conn, state, d_ord)
    except Exception as exc:
        print(f"[npc_sinks] wedding notices skipped: {exc}")
    own_econ = econ_st is None
    if own_econ:
        econ_st = _econ.load(conn)
    snap = feasts.titles_snapshot(conn)
    strength_of = {t["id"]: int(round(int(t.get("military_strength") or 0)
                                      / float(fm.GARRISON_BANDITRY_SCALE))) for t in title_list}
    holders = sorted({t["holder"] for t in title_list
                      if t.get("holder") and not t.get("is_player")})
    vals_all = temperament.values_for(conn, holders)
    fcache = {}
    done = 0
    for holder in holders:
        try:
            done += _ruler_month(conn, state, d, d_ord, mkey, holder, snap, vals_all.get(holder) or {},
                                 econ_st, strength_of, fcache, npc_debt)
        except Exception as exc:
            print(f"[npc_sinks] {holder} skipped: {exc}")
    if own_econ and done:
        _econ.save(conn, econ_st)
    return done


def _ruler_month(conn, state, d, d_ord, mkey, holder, snap, vals, econ_st, strength_of, fcache,
                 npc_debt):
    h = feasts.house_of(conn, holder, snap)
    if not h["top"] or npc_debt.status_of(state, h["top"]) != "solvent":
        return 0
    strength = sum(strength_of.get(t[0], 0) for t in snap.get(holder, ()))
    spendable = int(h["chest_d"]) - _reserve(vals, state, h, strength)
    if spendable <= 0:
        return 0
    inc = inclination(vals)
    done = 0
    holy = _faith_festivals(conn, holder, d.month, fcache)
    p = _clamp(FEAST_P_BASE + FEAST_P_SPAN * inc + (FEAST_P_HOLY if holy else 0.0),
               FEAST_P_MIN, FEAST_P_MAX)
    if h01(f"sink|feast|{holder}|{mkey}") < p:
        done += _feast(conn, state, d_ord, holder, h, vals, inc, spendable, holy, econ_st)
        spendable = int(h["chest_d"]) - _reserve(vals, state, h, strength)
    if spendable > 0 and h01(f"sink|tourney|{holder}|{mkey}") < _clamp(0.03 + 0.03 * inc, 0.005, 0.10):
        done += _tournament(conn, state, d_ord, holder, h, spendable, econ_st, snap, fcache)
        spendable = int(h["chest_d"]) - _reserve(vals, state, h, strength)
    if spendable > 0 and h01(f"sink|grand_hunt|{holder}|{mkey}") < _clamp(0.03 + 0.03 * inc, 0.005, 0.10):
        done += _grand_hunt(conn, state, d_ord, holder, h, spendable, econ_st, snap, fcache)
        spendable = int(h["chest_d"]) - _reserve(vals, state, h, strength)
    zeal = vals.get("zeal", 0)
    pe = max(ENDOW_P_BASE, ENDOW_P_BASE + ENDOW_P_ZEAL * zeal / 100.0)
    if spendable > 0 and h01(f"sink|endow|{holder}|{mkey}") < pe:
        done += _endow(conn, state, d_ord, holder, h, zeal, spendable, econ_st)
        spendable = int(h["chest_d"]) - _reserve(vals, state, h, strength)
    # CONVERSION O1: a Zealous ruler of a proselytizing faith may raise a seed chapel in a held county of
    # another faith (rare; the gates are in faith_seeds.npc_found_chapel, the coin goes to the church purse)
    from db import faith_seeds
    if spendable > 0 and h01(f"sink|seedchapel|{holder}|{mkey}") < faith_seeds.NPC_CHAPEL_P:
        done += faith_seeds.npc_found_chapel(conn, state, d_ord, holder, h, spendable, econ_st)
    return done


def _feast(conn, state, d_ord, holder, h, vals, inc, spendable, holy, econ_st):
    exp = feasts.expected_tier(h["rank"])
    want = exp + (1 if inc > FEAST_UP_AT else 0) - (1 if inc < FEAST_DOWN_AT else 0)
    inc_months = max(1, _income(state, h))
    if spendable > FEAST_RICH_MONTHS * inc_months:
        want += 1
    occasion = "holy_day" if holy else "feast"
    guests = feasts.fort_souls(conn, feasts.seat_fort(conn, h), exclude=(holder,))
    # the hungry county: a feeling ruler does not feast over it (the deed would be remembered)
    if feasts._dearth_counties(econ_st, h) and vals.get("compassion", 0) > HUNGRY_COMPASSION:
        return 0
    tier = _pick_tier(conn, h, want, occasion, FEAST_BUDGET_SHARE * spendable, econ_st=econ_st,
                      fin=state, day=d_ord, guests=guests)
    if not tier:
        return 0
    r = feasts.hold(conn, holder, tier, occasion, day=d_ord, econ_st=econ_st, fin_state=state,
                    guests=guests, downgrade=True, ai=True, h=h)
    if not r.get("ok"):
        return 0
    feasts._log(state, d_ord, "feast", ruler=holder, top=h["top"], tier=r["tier"],
                occasion=occasion, coin_d=r["coin_d"], food_pd=r["food_pd"],
                dearth=bool(r["dearth"]), opinion=r["opinion"], mult=r["mult"])
    return 1


def _endow(conn, state, d_ord, holder, h, zeal, spendable, econ_st):
    from db import religion_mechanics as rm
    kinds = [k for k in ("bell", "chapel", "glebe")
             if rm.ENDOWMENTS[k]["coin_d"] <= ENDOW_BUDGET_SHARE * spendable]
    if zeal < ENDOW_GLEBE_ZEAL:
        kinds = [k for k in kinds if k != "glebe"]
    if zeal < ENDOW_CHAPEL_ZEAL:
        kinds = [k for k in kinds if k == "bell"]
    if not kinds:
        return 0
    r = rm.endow(conn, holder, kinds[-1], day=d_ord, econ_st=econ_st, fin_state=state, h=h)
    if not r.get("ok"):
        return 0
    feasts._log(state, d_ord, "endow", ruler=holder, top=h["top"], gift=kinds[-1],
                coin_d=r["coin_d"], piety=r.get("piety", 0))
    return 1


def _war_titles(conn, fcache):
    if "_war_titles" not in fcache:
        from db import war_engine as we
        wt = {t for w in we.active_wars(conn) for t in (w.get("attacker_title"), w.get("defender_title"), *((we._det(w.get("detail")).get("allies") or {}).get("attacker") or ()), *((we._det(w.get("detail")).get("allies") or {}).get("defender") or ()))}
        fcache["_war_titles"], fcache["_pid"] = wt - {None, ""}, str(feasts._player_id(conn) or "")
    return fcache["_war_titles"]
def _gathering_guests(conn, holder, fort, snap, wt, fcache):
    from db import guests as G
    pid = fcache.get("_pid") or ""
    out = [c for c in sorted(snap) if c not in (holder, pid) and not ({t[0] for t in snap[c]} & wt) and (G.road_days(conn, c, fort) or 0) <= 10][:6]
    if pid and pid != holder and not ({t[0] for t in snap.get(pid, ())} & wt) and not G._is_dead_or_missing(conn, pid) and not G._is_captive(conn, pid) and (G.road_days(conn, pid, fort) or 0) <= 12:
        out.append(pid)
    return out
def _tournament(conn, state, d_ord, holder, h, spendable, econ_st, snap, fcache):
    rk = h.get("rank", "")
    if feasts.SINKS_OFF or ({t[0] for t in snap.get(holder, ())} & (wt := _war_titles(conn, fcache))) or (rk not in ("King", "Emperor", "Duke") and spendable < 1500): return 0
    from db import guests as G, tournaments as T
    fort, allowed = feasts.seat_fort(conn, h), (("royal", "grand", "local") if rk in ("King", "Emperor") else (("grand", "local") if rk == "Duke" else ("local",)))
    tier = next((t for t in allowed if T.TIERS[t]["prize_d"] + T.TIERS[t]["fee_d"] <= 0.45 * spendable), "")
    if not fort or not tier: return 0
    gids = _gathering_guests(conn, holder, fort, snap, wt, fcache)
    r = T.proclaim(conn, holder, tier, day_ord=d_ord + max(3, int(G.min_lead_days(conn, fort, gids) or 0)), guest_ids=gids, econ_st=econ_st, fin_state=state, ai=True)
    if not r.get("ok"): return 0
    h["chest_d"] = max(0, int(h["chest_d"]) - int(r["coin_d"]))
    feasts._log(state, d_ord, "tournament", ruler=holder, top=h["top"], tier=tier, coin_d=r["coin_d"], prize_d=r["prize_d"]); return 1
def _grand_hunt(conn, state, d_ord, holder, h, spendable, econ_st, snap, fcache):
    if feasts.SINKS_OFF or spendable < 300 or ({t[0] for t in snap.get(holder, ())} & (wt := _war_titles(conn, fcache))): return 0
    try: from db import guests as G, hunts
    except Exception: return 0
    fort = feasts.seat_fort(conn, h)
    if not fort or int((hunts.options(conn, holder, fort_id=fort) or {}).get("grand_cost_d") or 0) > 0.35 * spendable: return 0
    gids = _gathering_guests(conn, holder, fort, snap, wt, fcache)
    r = hunts.start_hunt(conn, holder, mode="grand", fort_id=fort, day_ord=d_ord + max(2, int(G.min_lead_days(conn, fort, gids) or 0)), guest_ids=gids, econ_st=econ_st)
    if not r.get("ok"): return 0
    cost = int(r.get("coin_d") or r.get("cost_d") or 0); h["chest_d"] = max(0, int(h["chest_d"]) - cost)
    feasts._log(state, d_ord, "grand_hunt", ruler=holder, top=h["top"], tier="grand", coin_d=cost); return 1
