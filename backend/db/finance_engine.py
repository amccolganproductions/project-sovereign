"""
finance_engine.py — the finances epic's engine ("The Sovereign's Purse").

M0: lazy schema, finance_state helpers, the ONE-TIME legacy redenomination
audit (ensure_money_scale).
M1: the monthly account — every titled realm's demesne pays its render on
the 1st of each month (coin to the treasury, provender to the larder),
wages drain it, vassals tribute one hop up, and the player's titles mint
characterful LedgerNodes a steward reports by letter. Plus STEWARDSHIP
(the martial-clone stat) and the treasury<->purse valve.

Doctrine (finance_model.py): every money field is INT64 silver pence.

Determinism contract (the war-epic lessons):
  * The sweep reads only DURABLE facts — node types, county blobs, quota
    tables, stored steward snapshots — never live positions.
  * All dice are h01-keyed on stable strings.
  * Each month's mutations (gold deltas, larder, LedgerNodes, cursor)
    commit as ONE transaction: a crash replays the month cleanly instead
    of double-applying bulk deltas.
"""
import json
import math
import zlib
import datetime

from db import finance_model as fm
from db import pass_memo

# ---------------------------------------------------------------------------
# Schema (lazy, idempotent — the war_engine._ALTERS pattern)
# ---------------------------------------------------------------------------

_ALTERS = [
    "ALTER TABLE GameState ADD finance_state STRING DEFAULT ''",
    # The economy's personal stat. Lazily materialized per soul by
    # stewardship_of on first ask (the martial precedent); -1 is the unset
    # sentinel, 0 a legal value.
    "ALTER TABLE Character ADD stewardship INT64 DEFAULT -1",
    # The feorm: a fortification's food store in person-days. -1 = never
    # touched; lazily seeded on first read (larder_of).
    "ALTER TABLE LocationNode ADD larder INT64 DEFAULT -1",
]

_NODE_CREATES = [
    # One node per struck ACCOUNT (not per line): id is deterministic
    # ("led|<title>|<day>|<kind>[|<seq>]") so crash-replay and catch-up
    # equivalence can gate on existence. lines = JSON [{label, amount}].
    "CREATE NODE TABLE LedgerNode (id STRING, title_id STRING, day INT64, "
    "kind STRING, net INT64, lines STRING, PRIMARY KEY (id))",
]

_configured = {"done": False}


def configure(conn):
    if conn.__dict__.get("_sov_ddl_finance_configure"):
        return
    ensure_schema(conn)
    ensure_money_scale(conn)
    try:
        consolidate_ruler_treasuries(conn)
    except Exception as exc:
        print(f"[finance] treasury consolidation on boot skipped: {exc}")
    _configured["done"] = True
    conn.__dict__["_sov_ddl_finance_configure"] = True


def ensure_schema(conn):
    if conn.__dict__.get("_sov_ddl_finance_engine"):
        return
    from db import schema as _schema
    _schema.ensure_migrations(conn)
    for stmt in _ALTERS + _NODE_CREATES:
        try:
            conn.execute(stmt)
        except Exception:
            pass  # already there
    conn.__dict__["_sov_ddl_finance_engine"] = True


# ---------------------------------------------------------------------------
# Small helpers (one-per-module h01 discipline)
# ---------------------------------------------------------------------------

def h01(key):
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


@pass_memo.memo("fin.raw", r"finance_state")
def _read_raw(conn):
    row = _one(conn, "MATCH (g:GameState) RETURN g.finance_state")
    return row[0] if row and row[0] else ""


def _load_state(conn):
    from db import econ as _econ_live
    if _econ_live._LIVE:
        live = _econ_live.live_get(conn, "fin")
        if live is not None:
            return live       # inside a daily_pass catch-up: the loop's in-memory state, not Kuzu
    from db import council_session as _cs_fe
    raw = _cs_fe.memo(("finance_state_raw", id(conn)), lambda: _read_raw(conn))
    try:
        return json.loads(raw) if raw else {}
    except Exception:
        return {}


def _save_state(conn, state):
    from db import econ as _econ_live
    if _econ_live._LIVE and _econ_live.live_get(conn, "fin") is state:
        return                # deferred: daily_pass saves at each month boundary and at the end
    _save_state_real(conn, state)


def _save_state_real(conn, state):
    from db import council_session as _cs_fe
    conn.execute("MATCH (g:GameState) SET g.finance_state = $s",
                 {"s": json.dumps(state)})
    _cs_fe.memo_drop(("finance_state_raw", id(conn)))


def _atomic(conn, stmts):
    """Run statements as one transaction when the engine supports manual
    transactions; plain-sequential otherwise. A failed statement inside a
    manual Kuzu txn auto-rolls the txn back (death-epic lesson), so the
    trailing ROLLBACK is best-effort."""
    try:
        conn.execute("BEGIN TRANSACTION")
    except Exception:
        for q, p in stmts:
            conn.execute(q, p or {})
        return
    i = -1
    try:
        for i, (q, p) in enumerate(stmts):
            conn.execute(q, p or {})
        i = len(stmts)
        conn.execute("COMMIT")
    except Exception as exc:
        # Say WHICH statement failed and whether a big string was written
        # before it in this txn: a rolled-back STRING update over ~1.5 KB
        # wedges the row (Kuzu 0.11.3) - the print is the evidence.
        big = sum(1 for q, p in stmts[:max(0, i)]
                  if any(isinstance(v, str) and len(v) > 1500
                         for v in (p or {}).values()))
        print(f"[finance] atomic rolled back at statement {i}/{len(stmts)} "
              f"({(stmts[i][0][:70] if 0 <= i < len(stmts) else 'COMMIT')!r}); "
              f"{big} big string writes before it: {exc}")
        try:
            conn.execute("ROLLBACK")
        except Exception:
            pass
        raise


# ---------------------------------------------------------------------------
# The redenomination audit (one-time, phase-stamped) — M0
# ---------------------------------------------------------------------------

# Stampless worlds are classified by data — on the AVERAGE title treasury,
# not the max (a single war-fattened legacy king can top 4000, but a legacy
# AVERAGE sits in the low hundreds while pence-native worlds seed every
# county at 2400+ (6000+ before scarcity v2.4); the two populations cannot meet in the middle).
# Scarcity v2.4 / F12: the cheaper starting chests (finance_model.SEED_TITLE_COUNTY 2400-4800,
# times a county's wealth_mult, plus the duchies and crowns) leave a poor pence-native world with
# an average title treasury near 1500-3000, which the old 3000 line read as LEGACY and would have
# multiplied by 160. The legacy average still sits in the low hundreds, so the line moves to 1000:
# above every legacy world, below every fresh one.
PENCE_NATIVE_MIN_AVG_TITLE_GOLD = 1000

_PHASES = [
    ("titles", "TitleNode.gold ×%d" % fm.REDENOM_TITLE_FACTOR,
     "MATCH (t:TitleNode) SET t.gold = coalesce(t.gold, 0) * "
     + str(fm.REDENOM_TITLE_FACTOR)),
    ("nobles", "noble Character.gold ×%d" % fm.REDENOM_NOBLE_FACTOR,
     "MATCH (c:Character) OPTIONAL MATCH (c)-[ht:HOLDS_TITLE]->(:TitleNode) "
     "WITH c, count(ht) AS nt "
     "WHERE coalesce(c.is_noble, false) OR nt > 0 "
     "SET c.gold = coalesce(c.gold, 0) * " + str(fm.REDENOM_NOBLE_FACTOR)),
    ("commoners", "commoner Character.gold ×%d" % fm.REDENOM_COMMONER_FACTOR,
     "MATCH (c:Character) OPTIONAL MATCH (c)-[ht:HOLDS_TITLE]->(:TitleNode) "
     "WITH c, count(ht) AS nt "
     "WHERE coalesce(c.is_noble, false) = false AND nt = 0 "
     "SET c.gold = coalesce(c.gold, 0) * " + str(fm.REDENOM_COMMONER_FACTOR)),
]


def stamp_new_world(conn, note="seeded-pence"):
    """Called at generation time: a pence-native world never migrates.
    Failure is survivable — ensure_money_scale's heuristic covers it."""
    try:
        ensure_schema(conn)
        consolidate_ruler_treasuries(conn, sync_books=False)
        state = _load_state(conn)
        state["redenom"] = {"done": True, "note": note}
        _save_state(conn, state)
    except Exception as exc:
        print(f"[finance] new-world stamp failed (heuristic will cover): {exc}")


def ensure_money_scale(conn):
    """One-time legacy → pence redenomination. Idempotent: each phase's
    mutation and its stamp commit together (atomic when the engine allows),
    so a crash resumes at the unfinished phase. Returns True if any phase
    ran on this call."""
    state = _load_state(conn)
    red = state.get("redenom") or {}
    if red.get("done"):
        return False

    if not red:
        # Nothing started: classify the world before touching anything.
        row = _one(conn, "MATCH (t:TitleNode) RETURN avg(coalesce(t.gold, 0)), count(t)")
        avg_title = float(row[0]) if row and row[0] is not None else 0.0
        n_titles = int(row[1]) if row and row[1] is not None else 0
        if avg_title >= PENCE_NATIVE_MIN_AVG_TITLE_GOLD or n_titles == 0:
            state["redenom"] = {"done": True, "note": "pence-native (heuristic)"}
            _save_state(conn, state)
            print(f"[finance] money scale: pence-native "
                  f"(avg title gold {avg_title:.0f} over {n_titles}); "
                  f"stamped, no migration")
            return False

    ran = False
    state["redenom"] = red
    for key, label, mutation in _PHASES:
        if red.get(key):
            continue
        red[key] = True
        _atomic(conn, [
            (mutation, None),
            ("MATCH (g:GameState) SET g.finance_state = $s",
             {"s": json.dumps(state)}),
        ])
        print(f"[finance] redenominated: {label}")
        ran = True

    red["done"] = True
    red["factor_title"] = fm.REDENOM_TITLE_FACTOR
    red["factor_noble"] = fm.REDENOM_NOBLE_FACTOR
    red["factor_commoner"] = fm.REDENOM_COMMONER_FACTOR
    _save_state(conn, state)
    print("[finance] money scale: legacy world redenominated to pence")
    return ran


# ---------------------------------------------------------------------------
# STEWARDSHIP — the martial_of clone (derive once, write back)
# ---------------------------------------------------------------------------

STEWARDSHIP_MIN, STEWARDSHIP_MAX = 0, 20

def stewardship_of(conn, cid):
    """The one economic stat: 0-20, derived once from genesis-static inputs
    (keyed dice + exact-token traits + roles + blood), then written back.
    Delegates derivation to skills._derive (one table, one curve)."""
    if not cid:
        # An empty seat must never out-earn a real steward of ordinary skill
        return 6
    row = _one(conn, "MATCH (c:Character {id: $id}) RETURN "
                     "coalesce(c.stewardship, -1), c.visible_traits, "
                     "c.hidden_traits, c.physical_traits, c.roles, "
                     "coalesce(c.is_noble, false)",
               {"id": cid})
    if not row:
        return 8
    if int(row[0] if row[0] is not None else -1) >= 0:
        return int(row[0])
    from db import skills as _skills
    val = _skills._derive(
        "stewardship", cid, (row[1] or []) + (row[2] or []) + (row[3] or []),
        row[4], bool(row[5]))
    try:
        conn.execute("MATCH (c:Character {id: $id}) SET c.stewardship = $v",
                     {"id": cid, "v": val})
    except Exception:
        pass  # read-only paths still get the derived value
    return val


# ---------------------------------------------------------------------------
# The larder (feorm) — person-days on the seat fortification
# ---------------------------------------------------------------------------

def larder_of(conn, fort_id, tier_n=2, econ=None):
    """Read the fort's larder (in person-days) from the barn, lazily seeding
    the barn and the LocationNode.larder facade on first touch."""
    if not fort_id:
        return 0
    row = _one(conn, "MATCH (l:LocationNode {id: $id}) RETURN "
                     "coalesce(l.larder, -1)", {"id": fort_id})
    if not row:
        return 0
    from db import econ as _econ
    own_econ = econ is None
    st = _econ.load(conn) if own_econ else econ
    dirty = bool(_econ.ensure_seeded(conn, st))
    barns = st.setdefault("barns", {})
    lval = int(row[0])
    if fort_id not in barns:
        seed = (lval if lval >= 0
                else fm.LARDER_SEED_BASE + fm.LARDER_SEED_PER_TIER * int(tier_n))
        barns[fort_id] = ({"grain_sack": round(float(seed) / 25.0, 2)}
                          if seed > 0 else {})
        dirty = True
    pd = _econ.barn_food_pd(st, fort_id)
    if lval < 0:
        conn.execute("MATCH (l:LocationNode {id: $id}) SET l.larder = $v",
                     {"id": fort_id, "v": pd})
    if own_econ and dirty:
        _econ.save(conn, st)
    return pd


def _seat_fort(conn, title_id):
    """The title's seat Fortification, via CAPITAL_LOCATION -> CONTAINS.
    Duke/King seats resolve to their capital county's Fortification.
    Returns a LocationNode id or None (never raises)."""
    try:
        from db import manpower as _mp
        m = _mp.capital_fort_map(conn)
        if m is not None:
            hit = m.get(title_id)
            return (hit[0] or hit[1]) if hit is not None else None
        row = _one(conn,
                   "MATCH (t:TitleNode {id: $t})-[:CAPITAL_LOCATION]->"
                   "(cap:LocationNode) "
                   "OPTIONAL MATCH (cap)-[:CONTAINS]->(f:LocationNode "
                   "{type: 'Fortification'}) "
                   "RETURN cap.id, cap.type, f.id "
                   "ORDER BY cap.id, f.id LIMIT 1",
                   {"t": title_id})
        if not row:
            return None
        if row[2]:
            return row[2]
        if row[1] == "Fortification":
            return row[0]
        from db import manpower as _mp
        cid = _mp.realm_seat_county(conn, title_id)
        if cid:
            frow = _one(conn,
                        "MATCH (c:LocationNode {id: $c})-[:CONTAINS]->"
                        "(f:LocationNode {type: 'Fortification'}) "
                        "RETURN f.id ORDER BY f.id LIMIT 1",
                        {"c": cid})
            if frow and frow[0]:
                return frow[0]
        frow = _one(conn,
                    "MATCH (cap:LocationNode {id: $cap})-[:CONTAINS]->"
                    "(c:LocationNode)-[:CONTAINS]->"
                    "(f:LocationNode {type: 'Fortification'}) "
                    "RETURN f.id ORDER BY c.id, f.id LIMIT 1",
                    {"cap": row[0]})
        if frow and frow[0]:
            return frow[0]
        return row[0]
    except Exception:
        return None


_seat_fort_of = _seat_fort


# ---------------------------------------------------------------------------
# Wages — from the ROLE_CATALOG quota (durable), by household tier
# ---------------------------------------------------------------------------

def _wage_quota(tier_n):
    """(monthly_wages_pence, boarded_heads) for a household of tier T1..T5,
    from the static ROLE_CATALOG quota — never the live roster."""
    from db.household_generator import ROLE_CATALOG
    t = max(1, min(5, int(tier_n))) - 1
    wages = 0
    heads = fm.FAMILY_BOARD_HEADS
    for key, spec in ROLE_CATALOG.items():
        n = int(spec["counts"][t])
        if n <= 0:
            continue
        heads += n
        per = fm.WAGE_BY_ROLE.get(key)
        if per is None:
            per = fm.WAGE_BY_RANK.get(spec.get("rank", "low"), 10)
        wages += n * per
    return wages, heads


def herald_wage(conn, holder_cid):
    """The monthly pence a household owes its herald: fm.HERALD_WAGE while one
    is seated at `holder_cid`'s court, else 0 (db/herald.py)."""
    try:
        from db import herald
        return herald.seat_wage(conn, holder_cid)
    except Exception as exc:
        print(f"[finance] herald wage skipped: {exc}")
        return 0


# ---------------------------------------------------------------------------
# The monthly sweep
# ---------------------------------------------------------------------------

_TIER_ORDER = {"Count": 1, "Duke": 2, "King": 3, "Emperor": 4}


def _month_key(d):
    return f"{d.year:04d}-{d.month:02d}"


def _bulk_world(conn):
    """One read of everything the month needs (bulk-first, then roll)."""
    titles = {}
    for r in _rows(conn,
                   "MATCH (t:TitleNode) "
                   "OPTIONAL MATCH (h:Character)-[:HOLDS_TITLE]->(t) "
                   "RETURN t.id, t.name, t.tier, coalesce(t.gold, 0), "
                   "h.id, h.roles, coalesce(t.military_strength, 0)"):
        tid = r[0]
        holder = r[4]
        roles = [str(x) for x in (r[5] or [])]
        row = titles.setdefault(tid, {
            "id": tid, "name": r[1] or tid, "tier": r[2] or "Count",
            "gold": int(r[3]), "holder": None, "is_player": False,
            # The banditry baseline reads it — through the scale that maps the
            # people's men in arms back onto the figure the roads were tuned to.
            "military_strength": int(round(int(r[6] or 0) * fm.GARRISON_BANDITRY_SCALE)),
        })
        if holder and row["holder"] is None:
            row["holder"] = holder
            row["is_player"] = "Player" in roles
    lieges = {}
    for r in _rows(conn, "MATCH (a:TitleNode)-[:DE_FACTO_VASSAL_OF]->"
                         "(b:TitleNode) RETURN a.id, b.id"):
        lieges[r[0]] = r[1]
    # County demesne: capital county blob + settlement counts by type.
    demesne = {}
    for r in _rows(conn,
                   "MATCH (t:TitleNode {tier: 'Count'})-[:CAPITAL_LOCATION]->"
                   "(cap:LocationNode) "
                   "OPTIONAL MATCH (cap)-[:CONTAINS]->(s:LocationNode) "
                   "RETURN t.id, cap.id, cap.blob, s.type, count(s)"):
        tid = r[0]
        d = demesne.setdefault(tid, {"county": r[1], "blob": r[2],
                                     "Settlement": 0, "Village": 0})
        stype = r[3]
        if stype in ("Settlement", "Village"):
            d[stype] += int(r[4])
    return titles, lieges, demesne


def _county_wealth_mult(demesne_row):
    try:
        blob = json.loads(demesne_row.get("blob") or "{}")
        return float(blob.get("wealth_mult") or 1.0)
    except Exception:
        return 1.0


def _people_and_governor_mult(conn, t, county, total, coin, cache=None, land_frac=0.0):
    """(total, coin) scaled by manpower.multipliers(people)['fields'] for the
    county and, for a player's title, titles.governor_mult (1.0 for his
    primary seat; 0.7 for a second county left ungoverned; a governor's
    regard between 0.6 and 1.0). Any failure leaves the figures as they were.
    `cache` (a dict the caller keeps for one month) holds the people blob so a
    hundred counties cost one read, not a hundred.
    `land_frac` (F4) is the share of this render that is LAND (villages, towns; never the works or the
    mine): that share is scaled by min(1, worked/arable), the decay of rent - an empty holding pays
    nothing until it is taken up again. The survey never sees it (it reads the undecayed base)."""
    m = 1.0
    try:
        if county:
            from db import manpower
            if cache is not None and "mst" in cache:
                mst = cache["mst"]
            else:
                mst = manpower.load_state(conn)
                if cache is not None:
                    cache["mst"] = mst
            people = (mst.get("counties") or {}).get(county)
            if people:
                m *= float(manpower.multipliers(people).get("fields") or 1.0)
                lf = max(0.0, min(1.0, float(land_frac or 0.0)))
                if lf > 0.0:
                    from db import econ_step
                    arable = manpower.ensure_arable(conn, people, county)
                    if arable > 0:
                        hands = (people.get("jobs") or {}).get("fields")
                        if hands is None:
                            hands = int(round(float(people.get("total") or 0) * 0.60))
                        worked_frac = min(1.0, econ_step.worked_land(hands, arable) / float(arable))
                        m *= 1.0 - lf * (1.0 - worked_frac)
    except Exception as exc:
        print(f"[finance] people multiplier skipped: {exc}")
    try:
        if t.get("is_player") and t.get("holder"):
            from db import titles
            m *= float(titles.governor_mult(conn, t["holder"], t["id"]) or 1.0)
    except Exception as exc:
        print(f"[finance] governor multiplier skipped: {exc}")
    if abs(m - 1.0) < 1e-9:
        return total, coin
    return int(round(total * m)), int(round(coin * m))


def harvest_mult(county_id, d, xy=None):
    """The harvest multiplier (0.70..1.25, scaled by summer weather and, in a regional
    drought year, by weather.DROUGHT_MULT when `xy` is given) for `county_id` at date `d` (or (year, month) / harvest_year int).
    The harvest year turns in September."""
    if isinstance(d, int):
        harvest_year = d
    elif isinstance(d, tuple):
        year, month = d[0], d[1]
        harvest_year = year if month >= 9 else year - 1
    else:
        harvest_year = d.year if d.month >= 9 else d.year - 1
    base = fm.HARVEST_BASE + h01(f"harvest|{county_id}|{harvest_year}") * fm.HARVEST_SPAN
    if (
        xy is not None
        and isinstance(xy, (list, tuple))
        and len(xy) >= 2
        and xy[0] is not None
        and xy[1] is not None
    ):
        from db import weather as _weather
        return base * _weather.summer_factor(
            _weather.summer_wetness_at(xy[0], xy[1], harvest_year)
        ) * _weather.drought_factor(xy[0], xy[1], harvest_year)   # regional dry run (scarcity v2.1)
    return base


def _render_base(drow, base_add=0):
    """A county's monthly render base before the wealth, harvest, tax and steward multipliers: the
    land (villages, towns, a city) plus what its works add. Pure math."""
    mult = _county_wealth_mult(drow)
    towns = cities = 0
    settlements = int(drow.get("Settlement") or 0)
    if settlements > 0:
        extra_towns = settlements - 1
        if mult >= fm.CITY_WEALTH_MULT_MIN:
            cities = 1
            towns = extra_towns * 0.5
        else:
            towns = 1 + extra_towns * 0.5
    villages = int(drow.get("Village") or 0)
    return (fm.RENDER_COUNTY_BASE_M + villages * fm.RENDER_VILLAGE_M
            + towns * fm.RENDER_TOWN_M + cities * fm.RENDER_CITY_M
            + int(base_add or 0))


def _render_base_surveyed(drow, base_add=0, mine_add=0, survey_mult=1.0):
    """The render base with the county's SURVEY applied to the NON-MINE part only (v2.19 P3: the
    steward's reassessment follows the commons' means; the precious-metal mine's share is struck from
    the seam and is not the commons' to owe, so no survey touches it). Pure math; the base itself at
    survey 1.0."""
    base = _render_base(drow, base_add)
    sm = float(survey_mult or 1.0)
    if sm == 1.0:
        return base
    mine = max(0, min(int(mine_add or 0), base))
    return mine + (base - mine) * sm


def _render_month(tid, drow, year, month, tax_rate, steward_stat, base_add=0, xy=None,
                  survey_mult=1.0, mine_add=0):
    """The demesne render for one county title, one month. Pure math.
    `base_add` is what the county's built works add to the base (finances II,
    finance_works.render_adders) — it rides every multiplier like the land.
    `survey_mult` (v2.19 P3, blob["survey_mult"]) scales the base EXCEPT the mine's share `mine_add`."""
    mult = _county_wealth_mult(drow)
    base = _render_base_surveyed(drow, base_add, mine_add, survey_mult)
    county = drow.get("county") or tid
    harvest = harvest_mult(county, (year, month), xy=xy)
    tax = fm.TAX_MULT.get(tax_rate, 1.0)
    # Economy round 2 S0: the steward's skill no longer scales the TAKE. The commons pay the render and
    # their board out of one purse, so a bigger take only moved folk coin from board to render and drove a
    # skilled steward's county into shortfall and flight (OPEN_ITEMS render modifiers). His skill now
    # works through levers that make value: rot, trains, haggling, works, graft, credit. `steward_stat`
    # stays in the signature for the callers.
    total = int(round(base * mult * harvest * tax))
    coin = int(round(total * fm.COIN_SHARE))
    kind = total - coin
    return total, coin, kind, harvest


def _survey_bases(demesne, county_blobs, fsw):
    """{county: its non-mine render base x its survey multiplier} for every county title: what the
    survey's medians are read against (pure math, no works adders). A county's live blob wins over
    the demesne row's snapshot."""
    out = {}
    for tid_ in sorted(demesne):
        drow_ = demesne[tid_]
        c_ = drow_.get("county")
        if not c_:
            continue
        b_ = county_blobs.get(c_) or fsw._blob(drow_)
        out[c_] = _render_base(drow_) * float((b_ or {}).get("survey_mult") or 1.0)
    return out


def _council_stewards(conn):
    """{ruler cid: his seated council steward's cid} - one read for the whole
    month (macro-economy M0: an NPC ruler's steward is real). The DURABLE
    council role, never a position: a steward away on the road is still the
    steward. Roles filter python-side (list predicates are a Kuzu-version
    lottery); the first by id wins, as for a player title."""
    out = {}
    try:
        for r in _rows(conn, "MATCH (c:Character) WHERE coalesce(c.council_of, '') <> '' "
                             "RETURN c.council_of, c.id, c.roles ORDER BY c.id"):
            roles = {str(x).strip().lower() for x in (r[2] or [])}
            if "steward" in roles and r[0] and r[0] not in out:
                out[r[0]] = r[1]
    except Exception as exc:
        print(f"[finance] council stewards skipped: {exc}")
    return out


def _hall_weight(drow):
    """An NPC Count's hall scales with his capital county's settlements
    (macro-economy M1.2): a one-village count keeps a small hall. Same
    town/city split as _render_month."""
    if not drow:
        return 1.0
    mult = _county_wealth_mult(drow)
    towns = cities = 0
    settlements = int(drow.get("Settlement") or 0)
    if settlements > 0:
        extra = settlements - 1
        if mult >= fm.CITY_WEALTH_MULT_MIN:
            cities = 1
            towns = extra * 0.5
        else:
            towns = 1 + extra * 0.5
    villages = int(drow.get("Village") or 0)
    raw = (fm.HALL_WEIGHT_BASE + fm.HALL_WEIGHT_VILLAGE * villages
           + fm.HALL_WEIGHT_TOWN * towns + fm.HALL_WEIGHT_CITY * cities)
    return min(1.0, max(float(fm.HALL_WEIGHT_MIN), raw / float(fm.HALL_WEIGHT_DIV)))


def _steward_snapshot(conn, state, title, seat_fort, stewards=None):
    """The per-title steward FACT: {cid, stw} resolved once and stored, so
    replays read the same value the live path did. Player titles prefer a
    'Steward'-roled soul at the seat; an NPC title reads its holder's seated
    council steward every month (M0; `stewards` is the month's one bulk read)
    and falls back to the holder only when none sits; the snapshot is
    replaced when the seated man (or the holder) changes."""
    snaps = state.setdefault("steward", {})
    snap = snaps.get(title["id"])
    if not title.get("is_player") and title.get("holder"):
        if stewards is None:
            stewards = _council_stewards(conn)
        cid = stewards.get(title["holder"]) or title["holder"]
        if snap and snap.get("cid") == cid:
            return snap
        snap = {"cid": cid, "stw": int(stewardship_of(conn, cid))}
        snaps[title["id"]] = snap
        return snap
    if snap and not (title.get("is_player") and seat_fort):
        return snap
    cid = title.get("holder")
    if title.get("is_player") and seat_fort:
        # A player title re-finds its steward every month, so the snapshot is
        # replaced when the seated man changes (a dismissed or dead steward
        # must not keep the account — nor his honesty roll, finances II).
        # The monthly read is of the DURABLE council role (council_of + the
        # Steward role), never a position: a steward away on the road is
        # still the steward. Roles filter python-side (list predicates are a
        # Kuzu-version lottery).
        found = None
        try:
            for r in _rows(conn, "MATCH (c:Character) WHERE c.council_of = $p "
                                 "RETURN c.id, c.roles ORDER BY c.id",
                           {"p": title.get("holder")}):
                roles = {str(x).strip().lower() for x in (r[1] or [])}
                if "steward" in roles:
                    found = r[0]
                    break
        except Exception:
            found = None
        if found:
            cid = found
        elif snap:
            return snap          # no council steward on record: keep what stood
        else:
            # First month ever: the original walk of the seat (souls on the
            # fort node — lazy keeps pre-materialization — and in its rooms;
            # *1.. because a zero lower bound is not portable across Kuzu
            # versions). Once stored it is never walked again.
            for q in ("MATCH (c:Character)-[:LOCATED_IN]->"
                      "(f:LocationNode {id: $f}) RETURN DISTINCT c.id, c.roles",
                      "MATCH (f:LocationNode {id: $f})-[:CONTAINS*1..4]->"
                      "(n:LocationNode)<-[:LOCATED_IN]-(c:Character) "
                      "RETURN DISTINCT c.id, c.roles"):
                try:
                    for r in _rows(conn, q, {"f": seat_fort}):
                        roles = {str(x).strip().lower() for x in (r[1] or [])}
                        if "steward" in roles:
                            found = r[0]
                            break
                except Exception:
                    continue
                if found:
                    cid = found
                    break
    if snap and snap.get("cid") == (cid or ""):
        return snap
    # An empty seat must never out-earn a real steward of ordinary skill
    stw = stewardship_of(conn, cid) if cid else 6
    snap = {"cid": cid or "", "stw": int(stw)}
    snaps[title["id"]] = snap
    return snap


def _occupied_counties(conn, titles, demesne):
    """(occupied_title_ids, occupied_county_ids): query OCCUPIED_BY once per month pass."""
    occ_tids, occ_cids = set(), set()
    try:
        rows = _rows(conn, "MATCH (g:TitleNode)-[:OCCUPIED_BY]->(o:TitleNode) "
                           "RETURN DISTINCT g.id, o.id ORDER BY g.id, o.id")
    except Exception:
        return occ_tids, occ_cids
    for gtid, otid in rows:
        if not gtid or gtid == otid:
            continue
        gh, oh = (titles.get(gtid) or {}).get("holder"), (titles.get(otid) or {}).get("holder")
        if gh and oh and gh == oh:
            continue
        occ_tids.add(gtid)
        cid = (demesne.get(gtid) or {}).get("county")
        if not cid:
            try:
                from db import manpower as _mp
                cid = _mp.county_of_title(conn, gtid)
            except Exception:
                cid = None
        if cid:
            occ_cids.add(cid)
    return occ_tids, occ_cids


def _withheld_tids(conn, title_list, lieges):
    """Ids of the titles whose holder stands in a RIPE depose plot against his liege and so
    withholds tribute this month (C8 Part 5; plot_depose.withholds_tribute). Read ONCE per
    monthly pass: the common case (no ripe depose plot) costs one flat query and no per-title
    reads. The coin stays in the vassal's own chest (nothing is minted or lost); the liege
    learns only by the shortfall and by word."""
    try:
        from db import plot_depose as _pd
        if not _pd._depose_rows(conn, ("ripe",)):
            return set()
        out = set()
        for x in title_list:
            lt = lieges.get(x["id"])
            if lt and _pd.withholds_tribute(conn, x["id"], lt):
                out.add(x["id"])
        return out
    except Exception as exc:
        print(f"[finance] withheld tribute unread: {exc}")
        return set()


def _tribute_cascade(title_list, titles, lieges, top_of, income_of, paid_out_of,
                     gold_delta, tribute_up_of, withheld_tids=()):
    """Macro-economy M1.1: a Duke/King/Emperor's pooled purse sends
    TRIBUTE_UP_PCT of its positive intake (own coin + tribute received + dues,
    less what its counties paid out) to its liege, lowest tier first so a king
    hears from his dukes. Counts already paid their one hop in step 1; a
    ruler's own titles pay each other nothing; player titles keep their path.
    Mutates gold_delta, income_of, paid_out_of, tribute_up_of."""
    tops = sorted((x for x in title_list
                   if x.get("holder") and not x["is_player"] and x["tier"] != "Count"
                   and (top_of.get(x["holder"]) or {}).get("id") == x["id"]
                   and lieges.get(x["id"])),
                  key=lambda x: (_TIER_ORDER.get(x["tier"], 0), x["id"]))
    for t in tops:
        lt = titles.get(lieges[t["id"]])
        if not lt or lt["id"] == t["id"] or (lt.get("holder") and lt["holder"] == t["holder"]):
            continue
        if t["id"] in withheld_tids:
            continue      # a vassal poised to break keeps his coin (C8): it stays in his own chest
        base = int(income_of.get(t["holder"], 0)) - int(paid_out_of.get(t["holder"], 0))
        amt = int(round(max(0, base) * fm.TRIBUTE_UP_PCT))
        if amt <= 0:
            continue
        # out of what his pooled chest holds (Argon fix1 review: an unbounded debit went under nothing)
        _held_t = [x for x in title_list if x.get("holder") == t["holder"]]
        amt = _pool_debit(_held_t, gold_delta, t["id"], amt)
        if amt <= 0:
            continue
        _lt_recv = (top_of.get(lt.get("holder")) or lt)["id"]
        gold_delta[_lt_recv] += amt
        tribute_up_of[t["id"]] = (amt, lt["id"])
        paid_out_of[t["holder"]] = paid_out_of.get(t["holder"], 0) + amt
        if lt.get("holder") and not lt.get("is_player"):
            income_of[lt["holder"]] = income_of.get(lt["holder"], 0) + amt


def _npc_household(state, top, drow, quota_wages, herald_w, lights, intake=None):
    """Macro-economy M1.2: an NPC top title's monthly household bill by means.
    The ROLE_CATALOG quota is scaled to the realm's MEANS: a customary hall
    costs HOUSEHOLD_INCOME_SHARE of the ruler's smoothed monthly intake
    (`state["npc_intake"][top]`, an EMA of his pooled gross income), held to
    HOUSEHOLD_SCALE_MIN..MAX of the tier's quota - one rule for every tier
    (measured 10-24: fixed per-tier halls left every count rich, every duke
    bleeding and both kings broke). Then the table he keeps (finance_policy's
    own multipliers, state["policy"][top]["table"], default customary), less
    the sworn men who have deserted a realm in receivership. Returns (wages,
    lights, customary_total, table)."""
    from db import finance_policy as fpol
    full = max(1, int(quota_wages - herald_w) + int(lights))
    ema = None
    if intake is not None:
        book = state.setdefault("npc_intake", {})
        old = book.get(top["id"])
        try:
            from db import ruler_ai
            eff = ruler_ai._steward_eff(state, top["id"])     # R5: his skill sets how current the books are
        except Exception:
            eff = 0
        # ASYMMETRIC: a skilled steward trims the hall fast when income FALLS; a rise is taken at the cautious
        # base rate, so one cog sale or harvest peak does not bloat the hall and bring retrenchment next month.
        alpha = fm.intake_ema_rate(eff) if (old is not None and float(intake) < float(old))             else fm.INTAKE_EMA_POOR
        ema = float(intake) if old is None else (
            (1.0 - alpha) * float(old) + alpha * float(intake))
        book[top["id"]] = round(ema, 2)
    if ema is None:
        wscale = _hall_weight(drow) if top["tier"] == "Count" else 1.0
    else:
        wscale = min(float(fm.HOUSEHOLD_SCALE_MAX), max(float(fm.HOUSEHOLD_SCALE_MIN),
                     float(fm.HOUSEHOLD_INCOME_SHARE) * ema / full))
    top["_wscale"] = round(float(wscale), 3)     # the hall's means: the court's table draws scale with it
    base_w = int(round((quota_wages - herald_w) * wscale)) + herald_w
    base_l = int(round(lights * wscale))
    table = fpol.policy_of(state, top["id"]).get("table", "customary")
    gone = int(((state.get("npc_debt") or {}).get(top["id"]) or {}).get("deserted") or 0)
    wages = max(0, int(round(base_w * fpol.TABLE_BOARD_MULT.get(table, 1.0)))
                - gone * int(fm.DESERTION_WAGE))
    lit = int(round(base_l * fpol.TABLE_LIGHT_MULT.get(table, 1.0)))
    return wages, lit, base_w + base_l, table


def npc_knight_delta_wage(state, tid, tier="Count"):
    """Monthly delta wage for an NPC top title's household knights above its
    static tier quota (Knights II K2; `_wage_quota` stays pure and static)."""
    try:
        from db import ruler_ai
        return int(ruler_ai.knight_delta_wage(state, tid, tier))
    except Exception:
        return 0


def _county_forts(conn):
    """{county id: its first Fortification id}, read once per connection (the seat of a county
    title; both the wages and the NPC barns find a ruler's house through it)."""
    county_forts = getattr(conn, "__dict__", {}).get("_sov_county_forts")
    if county_forts is None:
        county_forts = {}
        try:
            for r_cf in _rows(conn,
                              "MATCH (c:LocationNode {type: 'County'})-[:CONTAINS]->"
                              "(f:LocationNode {type: 'Fortification'}) "
                              "RETURN c.id, f.id ORDER BY c.id, f.id"):
                if r_cf[0] and r_cf[1] and r_cf[0] not in county_forts:
                    county_forts[r_cf[0]] = r_cf[1]
            conn.__dict__["_sov_county_forts"] = county_forts
        except Exception:
            pass
    return county_forts


def _county_size(drow):
    """How large a county is, for choosing a seat among several: its render base from the land,
    times its wealth (no works, no harvest). Pure."""
    return _render_base(drow, 0) * _county_wealth_mult(drow)


def _npc_seat(conn, top, held, demesne, county_forts, npc_seats=None):
    """The seat fort of an NPC ruler (review-fix M3, 10-25): the fort of a county whose COUNT title
    he holds - his top title's own capital county first (a count's county, a duke's or king's
    capital) when that county is still his, else the largest county he holds (ties by id). It
    follows what he holds: a duke whose capital county is taken, or who inherits elsewhere, keeps
    house at a county he still has, never at a fort that is now another lord's castle. Only a ruler
    who holds no county with a fort (a landless king living on tribute) keeps his title's own seat.
    One rule for the barn (step 2a), his household's souls and the castle book. Computed fresh;
    `npc_seats` is only this account's memo (a fresh dict each month), never a standing cache."""
    if npc_seats is not None and npc_seats.get(top["id"]):
        return npc_seats[top["id"]]
    mine = {}                                 # county -> its fort, for every Count title he holds
    for ht in held:
        if ht.get("tier") != "Count":
            continue
        cid_s = (demesne.get(ht["id"]) or {}).get("county")
        if cid_s and county_forts.get(cid_s):
            mine[cid_s] = county_forts[cid_s]
    seat = None
    top_cid = (demesne.get(top["id"]) or {}).get("county")
    if top_cid in mine:
        seat = mine[top_cid]
    if not seat and mine and top.get("tier") != "Count":
        cap = _seat_fort(conn, top["id"])
        if cap and cap in mine.values():
            seat = cap
    if not seat and mine:
        drow_of = {(demesne.get(ht["id"]) or {}).get("county"): demesne.get(ht["id"]) for ht in held
                   if ht.get("tier") == "Count"}
        best = min(mine, key=lambda c: (-_county_size(drow_of.get(c) or {}), c))
        seat = mine[best]
    if not seat:
        seat = _seat_fort(conn, top["id"])
        if not seat:
            for ht in sorted(held, key=lambda x: x["id"]):
                if ht["id"] != top["id"]:
                    seat = _seat_fort(conn, ht["id"])
                    if seat:
                        break
    if seat and npc_seats is not None:
        npc_seats[top["id"]] = seat
    return seat


def _set_shortfall(state, fort_id, short_pd):
    if short_pd > 0:
        state.setdefault("barn_shortfall", {})[fort_id] = int(short_pd)
    elif "barn_shortfall" in state:
        state["barn_shortfall"].pop(fort_id, None)


def _buy_real_shortfall(econ, seat_cid, food_keep_order, short_pd, avail_d):
    """Buy up to `short_pd` real food from `seat_cid`'s stock at live econ.price_d."""
    from db import econ as _econ, econ_catalog as _ecat
    grain_cost = 0
    if not seat_cid or avail_d <= 0 or _econ.is_siege_cut(econ, seat_cid):
        return 0, short_pd
    c_stock = ((econ.get("counties") or {}).get(seat_cid) or {}).get("stock") or {}
    for fg in food_keep_order:
        if short_pd <= 0 or avail_d <= 0:
            break
        fpd, have_u = float(_ecat.good_food_pd(fg)), float(c_stock.get(fg, 0.0) or 0.0)
        if fpd <= 0.0 or have_u <= 0.0:
            continue
        u_price = max(1, int(_econ.price_d(econ, seat_cid, fg)))
        want_u = min(have_u, math.ceil((short_pd / fpd) * 100.0) / 100.0)
        if int(math.ceil(want_u * u_price - 1e-9)) > avail_d:
            want_u = math.floor((avail_d / float(u_price)) * 100.0 + 1e-9) / 100.0
        took_u = _econ.take(econ, seat_cid, fg, want_u) if want_u > 0.0 else 0.0
        if took_u <= 0.0:
            continue
        cost_d = min(avail_d, max(1, int(round(took_u * u_price))))
        grain_cost += cost_d
        avail_d -= cost_d
        short_pd = max(0, short_pd - int(round(took_u * fpd)))
    return grain_cost, short_pd


def _flush_pass(conn, state, econ, ver_box):
    from db import econ as _econ
    _save_state_real(conn, state)
    with _econ.ECON_LOCK:
        _econ.refresh_if_stale(conn, econ, ver_box)
        _econ.save_real(conn, econ)
        ver_box[0] = _econ._ECON_VER
        ver_box[1] = conn.__dict__.get("_sov_econ_raw")


def open_warm_pass(conn, final_ord, state=None, econ=None):
    """Prepare one warm pass context for multi-day catch-ups so `fin`, `econ`,
    `master_status`, and knights sync load once across interleaved daily steps."""
    from db import econ as _econ, finance_sweep as fsw, virtues as _virtues
    if state is None:
        state = _load_state(conn)
    cursor = int(state.get("day") or 0)
    if cursor == 0 or final_ord - cursor > fm.CATCHUP_MAX_DAYS:
        cursor = final_ord - 1 if cursor == 0 else final_ord - fm.CATCHUP_MAX_DAYS
    if econ is None:
        econ = _econ.load(conn)
    first_ord = min(final_ord, cursor + 1)
    if _econ.ensure_seeded(conn, econ, first_ord, datetime.date.fromordinal(first_ord)):
        _econ.save_real(conn, econ)
    _cur_ver = conn.__dict__.get("_sov_econ_ver")
    ver_box = [int(_econ._ECON_VER if _cur_ver is None else _cur_ver),
               conn.__dict__.get("_sov_econ_raw")]
    try:
        from db import econ_step as _estep
    except ImportError:
        _estep = None
    master_status = {}
    if _estep is not None and hasattr(_estep, "read_master_status"):
        try:
            master_status = _estep.read_master_status(conn, econ)
        except Exception as exc:
            print(f"[finance] econ read_master_status skipped: {exc}")
    try:
        from db import knights
        knights.migrate_player(conn, state)
        knights.sync_player_titles(conn, state)
    except Exception as exc:
        print(f"[finance] knights sync skipped: {exc}")
    return {"state": state, "econ": econ, "cursor": cursor, "final_ord": int(final_ord),
            "ver_box": ver_box, "estep": _estep, "master_status": master_status,
            "fsw": fsw, "virtues": _virtues}


def daily_pass(conn, today_ord, events, _warm=None):
    """Once per crossed calendar day; strikes the account on each 1st of the
    month crossed after START_DATE (1066-01-01 skips opening-day billing).
    Cheap no-op on ordinary days."""
    from db import pass_memo as _pass_memo
    _pm_owner = _pass_memo.begin_pass()
    try:
        return _daily_pass_inner(conn, today_ord, events, _warm=_warm)
    finally:
        _pass_memo.end_pass(_pm_owner)


def _daily_pass_inner(conn, today_ord, events, _warm=None):
    import copy
    from db import econ as _econ
    from db.world_start import START_DATE
    own_scope = _warm is None
    if own_scope:
        state = _load_state(conn)
        if int(state.get("day") or 0) >= today_ord:
            return 0
        _warm = open_warm_pass(conn, today_ord, state=state)
    state, econ, ver_box = _warm["state"], _warm["econ"], _warm["ver_box"]
    final_ord = _warm["final_ord"]
    cursor = max(int(state.get("day") or 0), int(_warm["cursor"]))
    if cursor >= today_ord:
        return 0
    _estep, master_status = _warm["estep"], _warm["master_status"]
    fsw, _virtues = _warm["fsw"], _warm["virtues"]
    days = 0
    _prev_sim_day = getattr(_virtues._SIM, "day", None)
    _live = _econ.live_scope(conn, state, econ) if own_scope else None
    if _live is not None:
        _live.__enter__()
    try:
        for d_ord in range(cursor + 1, today_ord + 1):
            _econ.refresh_if_stale(conn, econ, ver_box)
            d = datetime.date.fromordinal(d_ord)
            _virtues.set_sim_day(d_ord)
            if fm.is_account_day(d) and d > START_DATE:
                _snap = (copy.deepcopy(state), copy.deepcopy(econ))
                try:
                    _run_month(conn, d, final_ord, events, state, econ=econ)
                except BaseException:
                    # a rolled-back month leaves no edits in memory: restore IN PLACE (identity kept)
                    state.clear(); state.update(_snap[0])
                    econ.clear(); econ.update(_snap[1])
                    raise
            _geld_day(conn, d, d_ord, final_ord, events, state)
            _church_ask_day(conn, d, d_ord, final_ord, events, state)
            if _estep is not None and hasattr(_estep, "roll_call_day"):
                try:
                    _estep.roll_call_day(conn, econ, d_ord, master_status)
                except Exception as exc:
                    print(f"[finance] econ roll_call_day skipped ({d_ord}): {exc}")
            # Finances II: the week is the working beat (the war engine's
            # replenish weekday, so the world has ONE weekly sweep), the day
            # carries the consumers (audits due, flags into deeds and cases, a
            # train's leg). Both are cursor-guarded inside the modules.
            if d_ord % 7 == 3:
                try:
                    fsw.weekly(conn, _this_module(), state, d, d_ord, econ=econ,
                               master_status=master_status)
                except Exception as exc:
                    print(f"[finance] weekly sweep skipped ({d_ord}): {exc}")
                try:
                    _castle_week(conn, state, d, d_ord, econ)
                except Exception as exc:
                    print(f"[finance] castle relief skipped ({d_ord}): {exc}")
            try:
                fsw.daily(conn, _this_module(), state, d_ord)
            except Exception as exc:
                print(f"[finance] daily consumers skipped ({d_ord}): {exc}")
            state["day"] = d_ord
            days += 1
            # real saves only at a month boundary (the next day opens a new month) and at the end
            if d_ord == final_ord or datetime.date.fromordinal(d_ord + 1).month != d.month:
                _flush_pass(conn, state, econ, ver_box)
    finally:
        _virtues.set_sim_day(_prev_sim_day)
        if _live is not None:
            _live.__exit__(None, None, None)
    return days


def _this_module():
    import sys
    return sys.modules[__name__]


def _castle_week(conn, state, d, d_ord, econ):
    """A lord's barns are one larder (scarcity v2.17, db/castellans.py): after the week's stores and
    prices, grain on the road lands and a held county in dearth or famine is sent grain from his other
    barns. Cheap when nothing is hungry and nothing is on the road: the world is read only then."""
    from db import econ as _econ
    from db import econ_catalog as _ecat
    hungry = any(_econ.band_of(econ, c) in (_ecat.BAND_DEARTH, _ecat.BAND_FAMINE)
                 for c in sorted((econ.get("counties") or {})))
    if not hungry and not state.get("castle_hauls"):
        return
    from db import castellans
    titles, _lieges, demesne = _bulk_world(conn)
    castellans.weekly(conn, _this_module(), state, d, d_ord, econ, titles, demesne)


def _people_of(econ, plan):
    """{county: people} for the counties of a ruler's house (the weight of his unnamed wages)."""
    from db import econ as _econ
    out = {}
    for c in sorted(set(plan.get("counties") or []) | {plan.get("county") or ""}):
        if c:
            out[c] = int(_econ._county_meta(econ, c)[0])
    return out


def _folk_add(credit, county, pence):
    """Note `pence` the month paid to the folk of `county` (scarcity v2.15 B)."""
    pence = int(pence)
    if county and pence > 0:
        credit[county] = credit.get(county, 0) + pence


def _folk_take(econ, taken, county, want):
    """What the commons of `county` can pay of `want` pence this month (review-fix B1, 10-25): what
    their purse holds less what the month has already asked of them (`taken`, {county: pence},
    debited from folk_d after the commit with the month's credits). Notes the take and returns it;
    a county with no econ row has no purse and pays nothing."""
    want = int(want)
    row = ((econ or {}).get("counties") or {}).get(county) if county else None
    if want <= 0 or not isinstance(row, dict):
        return 0
    have = max(0, int(row.get("folk_d") or 0) - int(taken.get(county, 0)))
    pay = min(want, have)
    if pay > 0:
        taken[county] = int(taken.get(county, 0)) + pay
    return pay


def _court_bill(titles, ctmap, county, holder, drew_d, dues_mult=1.0):
    """What a court's table owes for the ale and cloth it drew from its seat county's stock (v2.19 P3:
    the stock is the county's folk's, so the table PAYS them, the Count taking his market dues on the
    sale as on any sale out of the stock). Returns (chest_d, to_folk_d, dues_title, dues_d): the chest
    pays `chest_d`; `to_folk_d` reaches the county's folk; `dues_d` reaches `dues_title` - empty when
    the county's Count is the payer's own purse (the dues stay his) or the county has none. Pure; the
    caller debits the chest and makes the credits. `dues_mult` is the county's charter multiplier
    (merchant_travel.charter_mult)."""
    from db import merchant_travel as _mtr
    value = max(0, int(drew_d))
    ctid = (ctmap or {}).get(county, "") if county else ""
    if value <= 0 or ctid not in titles:
        return value, value, "", 0
    dues = int(_mtr.market_dues(value, dues_mult))
    if (titles.get(ctid) or {}).get("holder") == holder:
        return value - dues, value - dues, "", 0
    return value, value - dues, ctid, dues


def _sell_barns(conn, state, econ, titles, ctmap, top, holder, sales, heads_of, months, stores, mkey,
                folk_taken, gold_delta, income_of, seed_info_fn=None, top_of=None):
    """THE BARNS SOLD AT MARKET (v2.19): for each barn of a lord's (`sales`: {fort: the county it sells to}), the
    steward offers the food above `months` of the household's eating (castellans.sell_surplus: real goods barn ->
    the county's store, the price out of the county's folk_d, once a month a barn). The coin the folk paid reaches
    the lord's top title through the month's gold_delta - less the county Count's market dues when that is
    ANOTHER lord (the same rate as every sale out of a stock: market_dues x dues_mult) - and his income tally.
    `seed_info_fn` returns the month's castellans.county_seed_info map (built once a month by _run_month):
    the barn keeps its counties' seed back from the sale (R3).
    Returns (sacks of grain sold, pence the lord took)."""
    from db import castellans as _csb
    from db import merchant_travel as _mtb
    sacks, took = 0.0, 0
    _seed_info = seed_info_fn() if (seed_info_fn and sales) else None
    for dest, cid in sales.items():
        res = _csb.sell_surplus(econ, cid, dest, _csb.barn_reserve_pd(heads_of.get(dest, _csb.castle_heads()), months, stores),
                                mkey, pending=folk_taken, county_info=_seed_info)
        value = int(res["value"])
        if value <= 0:
            continue
        ctid = (ctmap or {}).get(cid, "")
        dues, dt = 0, ""
        if ctid in titles and (titles[ctid].get("holder") != holder):
            try:
                mult = float(_mtb.dues_mult(conn, state, ctid, cid, econ_st=econ))
            except Exception:
                mult = float(_mtb.charter_mult(econ, cid))
            dues, dt = int(_mtb.market_dues(value, mult)), ctid
        gold_delta[top["id"]] += value - dues
        took += value - dues
        sacks += float(res["sacks"])
        if holder and not top.get("is_player"):
            income_of[holder] = income_of.get(holder, 0) + value - dues
        if dt and dues > 0:
            _dh = titles[dt].get("holder")
            _dt_recv = ((top_of or {}).get(_dh) or titles[dt])["id"] if _dh else dt
            gold_delta[_dt_recv] += dues
            if _dh and not (titles[dt].get("is_player")):
                income_of[_dh] = income_of.get(_dh, 0) + dues
    return sacks, took


def _barn_heads(top, castles, seat):
    """{fort: souls at board} for a lord's barns: the seat's household (`_heads`, read from the month's wage
    step) and each castle's reduced one (the castle plan; castellans.castle_heads when it is not planned)."""
    from db import castellans as _csh
    out = {seat: int(top.get("_heads") or 0)} if seat else {}
    for c_ in castles or []:
        out[c_["fort"]] = int(c_.get("heads") or _csh.castle_heads())
    return out


def _pool_debit(held, gold_delta, first, amount):
    """Take `amount` out of a ruler's pooled chest: his title `first` (the top) first, then the others he
    holds by id, each only as far as it holds (standing gold plus the month's delta). Returns pence taken.
    (Argon fix1 review: a household bill charged to the top title alone drove it below nothing while his
    county titles kept their render; ruler_ai then spent those renders again and solvency's last guard
    minted the overdraw.)"""
    left = max(0, int(amount))
    order = sorted(held, key=lambda x: (x["id"] != first, x["id"]))
    for x in order:
        if left <= 0:
            break
        have = max(0, int(x.get("gold") or 0) + int(gold_delta.get(x["id"], 0)))
        take = min(left, have)
        if take > 0:
            gold_delta[x["id"]] = int(gold_delta.get(x["id"], 0)) - take
            left -= take
    return max(0, int(amount)) - left


def _pool_left(held, gold_delta):
    """What a ruler's pooled chest holds at this point of the month: the standing gold and the
    month's delta of every title he holds (ruler_ai.solvency sweeps them into his top title at the
    end), never below nothing. The NPC household and everything after it is paid out of this."""
    return max(0, sum(int(x.get("gold") or 0) + int(gold_delta.get(x["id"], 0)) for x in held))


def _house_county(top, held, demesne, render_of):
    """The county a ruler's household buys in: his top title's own county, else the first county
    among the titles he holds (sorted), else ''."""
    for t in [top] + sorted(held or [], key=lambda x: x["id"]):
        c = (demesne.get(t["id"]) or {}).get("county") or (render_of.get(t["id"]) or {}).get("county")
        if c:
            return c
    return ""


def _folk_split(line, pay, fallback=""):
    """Who got a waterfall payment `pay` for charge `line`: {county: pence}. A line names its
    county ('county') or its shares ('split': {county: pence}); otherwise `fallback`."""
    line = line or {}
    if line.get("county"):
        return {line["county"]: int(pay)}
    split = {c: int(v) for c, v in sorted((line.get("split") or {}).items()) if int(v) > 0}
    total = sum(split.values())
    if total > 0:
        out, left = {}, int(pay)
        keys = sorted(split)
        for i, c in enumerate(keys):
            n = left if i == len(keys) - 1 else min(left, int(pay) * split[c] // total)
            if n > 0:
                out[c] = n
            left -= n
        return out
    return {fallback: int(pay)} if fallback else {}


def _pay_relief_instalments(conn, state, titles, mkey, d_ord):
    """An heir's unpaid relief paid in instalments (M2, R8): feudal_dues.relief_instalments says who owes
    what; each goes TITLE -> TITLE through purse.transfer as far as the payer's chest holds, keyed per payer
    and month (a replayed month pays nothing twice). state["relief_due"][tid]["owed_d"] falls by what moved
    and a settled record is deleted. Returns the pence paid."""
    total = 0
    try:
        from db import feudal_dues as _fd
        from db import purse as _purse_rel
        rdue = state.get("relief_due") or {}
        for ptid, ltid, amt in _fd.relief_instalments(state, list(titles)):
            if ltid not in titles:
                continue
            rec = rdue.get(ptid)
            if isinstance(rec, dict) and rec.get("last_inst_m") == mkey:
                continue
            paid = int(_purse_rel.transfer(
                conn, ("title", ptid), ("title", ltid), int(amt), "feudal relief instalment",
                partial=True, key=f"relief_inst|{ptid}|{mkey}", day_ord=d_ord) or 0)
            if isinstance(rec, dict) and paid > 0:
                rec["owed_d"] = max(0, int(rec.get("owed_d") or 0) - paid)
                if rec["owed_d"] <= 0:
                    rdue.pop(ptid, None)
                else:
                    rec["last_inst_m"] = mkey
                total += paid
    except Exception as exc:
        print(f"[finance] relief instalments skipped: {exc}")
    return total


def _feudal_monthly_duties(conn, state, econ, d, d_ord):
    """The month's two feudal reckonings that nothing else called (review): an heir whose relief has stood
    unpaid a year loses his liege's opinion (check_relief_defaults stamps `default_penalized` on the record,
    so a replayed or later month never penalises the same relief twice), and each NPC lord whose heir has
    come of age asks the knighting aid (ask_aid skips a key already in aids_asked; by_temper lets a generous
    lord decline). The player is never levied here: aid_occasions_due leaves him out."""
    try:
        from db import feudal_dues as _fd
        _fd.check_relief_defaults(conn, state, d_ord)
    except Exception as exc:
        print(f"[finance] relief defaults skipped: {exc}")
    try:
        from db import feudal_dues as _fd
        for occ in _fd.aid_occasions_due(conn, d, state):
            _fd.ask_aid(conn, occ["lord_cid"], occ["occasion"], occ["key"], d_ord,
                        state=state, econ_st=econ, by_temper=True)
    except Exception as exc:
        print(f"[finance] heir aid skipped: {exc}")


def _run_month(conn, d, today_ord, events, state, econ=None):
    """Strike the month's account for every titled realm. All mutations for
    the month — gold deltas, larder, LedgerNodes, the cursor — commit as one
    transaction; the LedgerNode existence check makes retries no-ops."""
    d_ord = d.toordinal()
    from db import econ as _econ
    from db import econ_catalog as _ecat
    if econ is None:
        econ = _econ.load(conn)
        _econ.ensure_seeded(conn, econ, d_ord, d)
    titles, lieges, demesne = _bulk_world(conn)
    if not titles:
        return

    # Idempotence gate: if ANY title already minted this month's account,
    # the whole month already committed (it's one transaction).
    probe_gate = _one(conn, "MATCH (l:LedgerNode {kind: 'month', day: $d}) "
                            "RETURN l.id ORDER BY l.id LIMIT 1", {"d": d_ord})
    if probe_gate:
        return

    try:        # the month's reckoning opens every strongbox: the wage/spend/tax/loan readers read purses
        from db import strongbox
        strongbox.withdraw_all(conn)
    except Exception as exc:
        print(f"[finance] strongboxes not opened: {exc}")

    tax_rates = state.setdefault("tax", {})
    # Hysteresis: a rate set through the steward binds from the NEXT account.
    tax_next = state.get("tax_next") or {}
    for tid_n, rate_n in sorted(tax_next.items()):
        if rate_n in fm.TAX_MULT:
            tax_rates[tid_n] = rate_n
    state["tax_next"] = {}
    # ...and so does a portion set for the head's kin (scarcity v2.15 G: db/portions.py).
    from db import portions as _pt
    _pt.promote(state)
    unrest = state.setdefault("unrest", {})
    arrears = state.setdefault("arrears", {})
    squeeze = state.setdefault("squeeze", {})
    gold_delta = {tid: 0 for tid in titles}
    folk_credit = {}           # county -> pence the month's purchases from local folk put in its folk_d
                               # (scarcity v2.15 B); applied to the econ state right after the commit
    folk_taken = {}            # county -> pence the commons paid of the coin render (review-fix B1);
                               # debited from folk_d with the credits, after the commit
    extra_folk_taken = {}      # county -> off-the-books commodity skim sale debits (never touches render_paid_d)
    comm_skims = []            # (title, flag, fort_id, county) recorded post-commit
    marshal_skims_paid = []    # (title, flag, fort_id, county) recorded post-commit
    church_credit = {}         # county -> pence an abbey loan's repayment / gage put back in its church_d
                               # (comb f1); applied to the econ state with the folk's credits
    mkey_r = _month_key(d)
    ledger_creates = []
    letters = []  # (steward_cid, holder_cid, body) — minted post-commit
    title_list = sorted(titles.values(), key=lambda t: t["id"])

    # 1) Renders (Count titles only) + tribute one hop up.
    #    Finances II: built works add to the base; unrest and banditry take
    #    from the coin (never more than half, together); a gaged county's
    #    coin goes to its creditor instead of the chest.
    from db import finance_sweep as fsw
    render_of = {}
    _people_cache = {}         # the people, read ONCE per month for every county
    county_blobs = {}          # the ONE shared dict every module reads and mutates
    _seed_info_cell = [None]   # castellans.county_seed_info, built once a month on the first barn sale (R3)

    def _seed_info_fn():
        if _seed_info_cell[0] is None:
            from db import castellans as _csi
            _seed_info_cell[0] = _csi.county_seed_info(conn, fin_state=state, econ=econ,
                                                       titles=titles, demesne=demesne)
        return _seed_info_cell[0]
    survey_refs_cell = [None]  # the realm's medians the survey measures against (v2.19 P3), read once a month
    surveyed = set()           # counties whose blob took a survey this month (written once, after the AI's)
    tallage_paid = {}          # county -> pence an NPC lord's tallage took (in folk_taken too; the render's own
                               # tally in the econ record leaves it out)
    module_stmts = []
    # The steward's first care (Commodities W1): envelopes bind on the
    # household's TOP title (finance_policy promotes only there), so a county
    # reads its holder's top title's focus. Ties break by id (deterministic).
    from db import finance_policy as _fpol
    _top_of = {}
    for _t in title_list:
        _h = _t.get("holder")
        if _h and (_h not in _top_of or (_TIER_ORDER.get(_t["tier"], 0), _t["id"])
                   > (_TIER_ORDER.get(_top_of[_h]["tier"], 0), _top_of[_h]["id"])):
            _top_of[_h] = _t
    # Align the player's top title with ranked_held_titles (consistent with ledger_view & treasury_chest).
    for _h in sorted({t["holder"] for t in title_list if t.get("is_player") and t.get("holder")}):
        _pt_id = top_title_id(conn, _h, is_player=True)
        if _pt_id and _pt_id in titles:
            _top_of[_h] = titles[_pt_id]

    def _top_tid(tid):
        _t0 = titles.get(tid)
        _h0 = _t0.get("holder") if _t0 else None
        return _top_of[_h0]["id"] if (_h0 and _h0 in _top_of) else tid

    # Fold any standing subordinate TitleNode.gold into each ruler's top-title Realm Treasury
    # (zero net world coin change; guarantees unified treasury even after direct mid-month writes).
    for _t in title_list:
        _h = _t.get("holder")
        if _h and _h in _top_of and _t["id"] != _top_of[_h]["id"] and int(_t.get("gold") or 0) > 0:
            _g = int(_t["gold"])
            gold_delta[_top_of[_h]["id"]] += _g
            gold_delta[_t["id"]] -= _g
    council_stewards = _council_stewards(conn)     # M0: NPC stewards are real
    # World-titles E1: an NPC duke's or king's TOP title is no Count and gets no snapshot of its own
    # (a snapshot there would also give it a skim roll, audits and a ledger letter). Its steward is the
    # holder's council steward, the same man every one of his Count snapshots carries, so the top
    # title's skill is ALIASED here from one of them. Nothing iterates "steward_top": only the skill
    # lookups (ruler_ai._steward_eff, finance_works._eff_skill) read it, so nothing can double-count.
    steward_top = state["steward_top"] = {}
    top_of_title = state["steward_policy_tid"] = {}   # county title -> its holder's TOP title (where the focus policy binds)
    income_of = {}             # holder cid -> gross coin income of his realm this month
    coin_of = {}               # holder cid -> coin render of his held counties
    paid_out_of = {}           # holder cid -> tribute his counties paid to OTHER lords
    tribute_up_of = {}         # title id -> (pence sent up, liege title id)
    _withheld = _withheld_tids(conn, title_list, lieges)   # C8: vassals in a ripe depose plot keep their tribute
    _occ_tids, _occ_cids = _occupied_counties(conn, titles, demesne)
    state["render_last"] = {}  # the player's titles' render this account (the book's due / gathered / short)
    for t in title_list:
        if t["tier"] != "Count" or t["id"] not in demesne:
            continue
        rate = tax_rates.get(t["id"], "customary")
        seat = _seat_fort(conn, t["id"]) if t["is_player"] else None
        t["_seat"] = seat
        snap = _steward_snapshot(conn, state, t, seat, stewards=council_stewards)
        if t.get("holder"):
            _top_t = _top_of.get(t["holder"])
            if _top_t and _top_t["id"] != t["id"]:
                # a PLAYER duke/king's top title too (his own Count snapshot): econ_buy_grain,
                # the loans and the works read his steward through here, else he read as skill 0
                steward_top.setdefault(_top_t["id"], dict(snap))
                top_of_title[t["id"]] = _top_t["id"]
        drow = demesne[t["id"]]
        county = drow.get("county") or ""
        blob = county_blobs.setdefault(county, fsw._blob(drow)) if county else {}
        if t["id"] in _occ_tids or (county and county in _occ_cids):
            sm_occ = float(blob.get("survey_mult") or 1.0) if blob else 1.0
            render_of[t["id"]] = {
                "total": 0, "coin": 0, "kind": 0, "tribute": 0, "harvest": 1.0,
                "seat": seat, "snap": snap, "rate": rate, "county": county,
                "drain": {}, "gage": None, "gaged_d": 0, "adders": 0, "wants_mod": 0.0,
                "due_d": 0, "paid_d": 0, "short_d": 0, "mine_d": 0,
                "survey": None, "survey_mult": sm_occ, "ride": None, "occupied": True,
            }
            if t["is_player"]:
                state.setdefault("render_last", {})[t["id"]] = {
                    "mkey": mkey_r, "due_d": 0, "paid_d": 0, "short_d": 0, "mine_d": 0,
                    "ride_lost_d": 0, "survey_mult": round(sm_occ, 4), "survey": None,
                    "occupied": True,
                }
            continue
        adders, mine_add = fsw.render_adders_split(conn, blob, drow.get("Village"), county) if county else (0, 0)
        _ptid = (_top_of.get(t.get("holder")) or t)["id"]
        # THE SURVEY (v2.19 P3): every few years the steward reassesses the customary render against the
        # commons' means; the multiplier sits in the county blob and scales the NON-MINE base only.
        sm = float(blob.get("survey_mult") or 1.0) if blob else 1.0
        survey_info = None
        if county and isinstance(econ, dict) and county in (econ.get("counties") or {}):
            _ordered = bool((state.get("survey_order") or {}).get(county))
            _m_idx = d.year * 12 + d.month
            if _ordered or any(_fpol.survey_due(county, _m_idx, _n, blob, mkey_r)
                               for _n in _fpol.SURVEY_INTERVALS):
                _lv = None
                if t.get("holder") and not t["is_player"]:
                    try:
                        from db import temperament as _tmp
                        _lv = _tmp.values_for(conn, [t["holder"]]).get(t["holder"])
                    except Exception as exc:
                        print(f"[finance] survey temper unread ({county}): {exc}")
                if _ordered or _fpol.survey_due(county, _m_idx, _fpol.survey_months(_lv), blob, mkey_r):
                    if survey_refs_cell[0] is None:
                        survey_refs_cell[0] = _fpol.survey_refs(
                            econ.get("counties") or {}, _survey_bases(demesne, county_blobs, fsw))
                    got_s = _fpol.survey_step(sm, county, econ.get("counties") or {},
                                              _render_base(drow) * sm, survey_refs_cell[0], _lv)
                    if got_s:
                        sm, survey_info = got_s[0], dict(got_s[1])
                        blob["survey_mult"] = sm
                        blob["survey_last"] = mkey_r
                        surveyed.add(county)
                        (state.get("survey_order") or {}).pop(county, None)
        total, coin, kind, harvest = _render_month(
            t["id"], drow, d.year, d.month, rate,
            _fpol.focus_steward_stat(state, _ptid, snap["stw"]), base_add=adders,
            xy=((econ or {}).get("counties", {}).get(county) or {}).get("xy"),
            survey_mult=sm, mine_add=mine_add)
        # The mine's share of the render (review-fix B1): its part of the base, so every multiplier
        # below rides it exactly as it rides the land (the survey leaves it alone).
        _base = _render_base_surveyed(drow, adders, mine_add, sm)
        mine_frac = (max(0.0, min(1.0, float(mine_add) / _base))
                     if mine_add > 0 and _base > 0 else 0.0)
        _share = _fpol.focus_coin_share(state, _ptid)
        if _share != fm.COIN_SHARE:
            coin = int(round(total * _share))
            kind = total - coin
        # Military options: the people in the fields and the county's governor
        # ride the render like the land (both exactly 1.0 at the defaults —
        # one county, the lord in his own seat, six in ten on the land).
        # F4: the land's share of the surveyed base decays with the holdings left unworked (works and
        # the mine do not); the survey above read the undecayed base.
        _land_frac = (max(0.0, min(1.0, _render_base(drow) * sm / _base)) if _base > 0 else 0.0)
        total, coin = _people_and_governor_mult(conn, t, county, total, coin,
                                                cache=_people_cache, land_frac=_land_frac)
        kind = total - coin
        # The county's wants earn it a modifier (scarcity v2.5, econ_step.month_people): +5% while a
        # named luxury is met, +10% while every want is, clamped to +/-10%, read a month behind. It no
        # longer multiplies the RENDER (user, 10-25: a content county should EARN more, the lord's
        # take should not simply rise): it multiplies the county's workshop value added in the folk
        # accounts (econ_step.settle_folk_month), so the craftsmen are paid more and the folk can
        # pay the render. Kept here only for the book's note. A boon only; none when unset.
        wants_mod = float((((econ or {}).get("counties") or {}).get(county) or {}).get("render_mod") or 0.0)
        wants_mod = max(-_ecat.RENDER_MOD_MAX, min(_ecat.RENDER_MOD_MAX, wants_mod))
        # A squeezed county pays the geld's shortfall in sweat — once.
        if squeeze.pop(t["id"], None):
            total = int(round(total * fm.SQUEEZE_RENDER_MULT))
            coin = int(round(coin * fm.SQUEEZE_RENDER_MULT))
            kind = total - coin
            unrest[t["id"]] = min(100, unrest.get(t["id"], 0) + fm.SQUEEZE_UNREST)
        if county and econ and _econ.edict_active(econ, county, "remit", d_ord):
            kind = 0
        # THE RENDER RIDE (Living Towns P3, db/render_ride.py): the lord's SEAT county sends its
        # render to the keep in its reeves' hands. Planned BEFORE the drain (reads only), so a
        # county that cannot ride keeps the statistical roads-and-graft cuts whole; one that
        # rides has them as events below instead, never both.
        _ride_plan = None
        if t["is_player"] and county:
            try:
                from db import render_ride as _rr
                _ride_plan = _rr.plan(conn, t, county, drow, mkey_r)
            except Exception as exc:
                print(f"[finance] render ride unplanned ({county}): {exc}")
                _ride_plan = None
            if not _ride_plan and (state.get("render_rides") or {}).get("county") == county:
                # this county rode before and does not this month (the seat moved, its places
                # are gone): last month's ride must not stand as the latest (review 2026-11-10).
                # town_reports stay: what was reported keeps its date.
                state.pop("render_rides", None)
        coin, drain = fsw.drain(state, t["id"], county, blob, coin, d_ord, ride=bool(_ride_plan))
        # THE COMMONS PAY THE COIN RENDER (review-fix B1, user 10-25): the render was minted from the
        # land with no payer and the world's coin grew six-fold in five years. Now the reeves gather
        # it from the county's folk_d - what the folk hold, never more - before any of the month's
        # debits; only the precious-metal mine's share is struck from the seam (a named source).
        # What the folk cannot pay is NOT collected: the chest gets what was gathered, the tribute
        # and the gage come out of that, and the shortfall is poverty on the existing ladder
        # (econ_step.poverty_unrest), felt as unrest this month. The folk's balance here includes
        # last month's credits; this month's credits land after the commit, with this debit.
        mine_d = int(round(coin * mine_frac)) if mine_frac > 0 else 0
        due_d = max(0, coin - mine_d)
        if _ride_plan:
            # THE FARM OF THE RENDER (db/town_liberties.py): a town that farms pays its fixed farm
            # in place of its weighted share; the bill the folk are asked for moves by the difference
            try:
                due_d = _rr.farm_due(_ride_plan, due_d)
            except Exception as exc:
                print(f"[finance] farm of the render skipped ({county}): {exc}")
        paid_d = _folk_take(econ, folk_taken, county, due_d)
        short_d = due_d - paid_d
        coin = mine_d + paid_d
        # The ride carries what the commons paid AND the mine's share (else the seam's silver
        # would escape both the old cuts and the new events). The chest gets what was DELIVERED;
        # a robbed share goes to the outlaw's purse (or back to the folk when no outlaw soul
        # exists), a crooked reeve's skim to his own purse - all in this month's transaction.
        # The tribute and the gage come out of what arrived.
        ride = None
        if _ride_plan:
            try:
                ride = _rr.resolve(_ride_plan, state, blob, coin, d_ord, mkey_r)
            except Exception as exc:
                print(f"[finance] render ride unsettled, the render arrives whole ({county}): {exc}")
                ride = None
            if ride:
                coin = int(ride["delivered_d"])
                module_stmts.extend(ride["stmts"])
                _folk_add(folk_credit, county, ride["to_folk_d"])
        tribute = int(round(coin * fm.TRIBUTE_PCT)) if lieges.get(t["id"]) else 0
        if (tribute and t.get("holder")
                and (titles.get(lieges[t["id"]]) or {}).get("holder") == t["holder"]):
            # one purse: a ruler pays no tribute to himself (M1.1) - the player too: a player-duke's
            # book showed his county paying his own duchy (world-titles, 10-28)
            tribute = 0
        if tribute and t["id"] in _withheld:
            print(f"[finance] {t['id']} withholds tribute from {lieges[t['id']]} (depose plot)")
            tribute = 0       # the coin stays in the county's own chest
        gage = fsw.gage_of(state, county) if county else None
        gaged_d = 0
        if gage:
            # The creditor takes up to the balance and the loan comes down;
            # what is left of the render stays with the title.
            loans_mod = fsw._mod("finance_loans")
            try:
                ga = loans_mod.gage_apply(conn, state, county, coin - tribute, econ_st=econ)
                gaged_d = int(ga.get("to_creditor") or 0)
                module_stmts.extend(ga.get("stmts") or [])
                for _cc, _cn in sorted((ga.get("church_credit") or {}).items()):
                    _folk_add(church_credit, _cc, _cn)
            except Exception as exc:
                print(f"[finance] gage skipped ({county}): {exc}")
                gaged_d = 0
        gold_delta[_top_tid(t["id"])] += coin - tribute - gaged_d
        if tribute and lieges[t["id"]] in gold_delta:
            gold_delta[_top_tid(lieges[t["id"]])] += tribute
        if t.get("holder") and not t["is_player"]:
            income_of[t["holder"]] = income_of.get(t["holder"], 0) + coin
            coin_of[t["holder"]] = coin_of.get(t["holder"], 0) + coin
            if tribute:
                paid_out_of[t["holder"]] = paid_out_of.get(t["holder"], 0) + tribute
            lh = (titles.get(lieges.get(t["id"])) or {}).get("holder")
            if tribute and lh and lh != t["holder"] and not (titles[lieges[t["id"]]].get("is_player")):
                income_of[lh] = income_of.get(lh, 0) + tribute
        render_of[t["id"]] = {"total": total, "coin": coin, "kind": kind,
                              "tribute": tribute, "harvest": harvest,
                              "seat": seat, "snap": snap, "rate": rate,
                              "county": county, "drain": drain, "gage": gage,
                              "gaged_d": gaged_d, "adders": adders, "wants_mod": wants_mod,
                              "due_d": due_d, "paid_d": paid_d, "short_d": short_d, "mine_d": mine_d,
                              "survey": survey_info, "survey_mult": sm, "ride": ride}
        if t["is_player"]:
            # the book shows what was due, what the reeves gathered and what fell short
            state.setdefault("render_last", {})[t["id"]] = {
                "mkey": mkey_r, "due_d": int(due_d + mine_d), "paid_d": int(coin),
                "short_d": int(short_d), "mine_d": int(mine_d),
                # what the ride lost on the road and to its reeves (gathered = due - short - this)
                "ride_lost_d": int((ride or {}).get("robbed_d", 0)) + int((ride or {}).get("skim_d", 0)),
                "survey_mult": round(float(sm), 4),     # the steward's survey standing on the render (v2.19 P3)
                "survey": survey_info}
        u = unrest.get(t["id"], 0) + fm.UNREST_DRIFT.get(rate, -1)
        if county and blob:
            from db import finance_works as _fw_u
            u += _fw_u.military_unrest_delta(blob)
        if short_d > 0:
            from db import econ_step as _estep_p
            u += _estep_p.poverty_unrest({"bill_d": due_d, "short_d": short_d})
        unrest[t["id"]] = max(0, min(100, u))

    for t in title_list:
        if t["is_player"] and "_seat" not in t:
            t["_seat"] = _seat_fort(conn, t["id"])
            _steward_snapshot(conn, state, t, t["_seat"])

    # 1a) NPC market money lands BEFORE the ruler AI so the dues count toward
    #     its budget (macro-economy RV 9/10). Workshop production dues are gone
    #     (coin conservation 2026-10-25: the output already sits in the county
    #     store the title sells - a double count).
    trains_mod = fsw._mod("merchant_travel")
    for t in title_list:
        if t["is_player"]:
            continue
        dues = 0
        if trains_mod and hasattr(trains_mod, "take_dues"):
            try:
                dues = int(trains_mod.take_dues(state, t["id"]))
                dues = int(round(dues * _fpol.focus_dues_mult(
                    state, (_top_of.get(t.get("holder")) or t)["id"])))
            except Exception:
                dues = 0
        pcounty = (demesne.get(t["id"]) or {}).get("county") if t["tier"] == "Count" else None
        # Trade pays its way: the trains' dues are no longer a credit made here - the market dues
        # reach the title as each sale is struck (merchant_travel.folk_buy / folk_sell; v2.19 B: the
        # market is its folk's, the lord takes dues) - and the coin for goods the title itself sold
        # moved when they loaded. What this step does is close the month's trade book: what the title
        # was PAID for its own goods and the dues it took are gross income.
        if trains_mod and hasattr(trains_mod, "strike_trade_month"):
            try:
                _tm = trains_mod.strike_trade_month(state, t["id"])
                # v2.19 B: the market's sales pay the county's folk; the title's income is its own
                # sales (out_d: barn goods, wains, cogs) and the market dues it took (dues_d)
                _ti = int(_tm.get("out_d") or 0) + int(_tm.get("dues_d") or 0)
                if t.get("holder") and _ti:
                    income_of[t["holder"]] = income_of.get(t["holder"], 0) + _ti
            except Exception:
                pass
        if dues and pcounty:
            # the chain's graft reaches the dues too (tuning round 2: the rich live
            # on dues, and graft that only touched the render never reached them)
            _gr = fsw._mod("graft")
            if _gr:
                dues = int(dues * _gr.graft_mult(county_blobs.get(pcounty)
                                                 or fsw._blob(demesne.get(t["id"]) or {})))
        if dues:
            gold_delta[_top_tid(t["id"])] += dues
            if t.get("holder"):
                income_of[t["holder"]] = income_of.get(t["holder"], 0) + dues

    # 1a') The tribute cascade (M1.1), lowest tier first so a king hears from
    #      his dukes.
    _tribute_cascade(title_list, titles, lieges, _top_of, income_of,
                     paid_out_of, gold_delta, tribute_up_of, withheld_tids=_withheld)

    # 1b) The modules' month (works, policy, the skim, the retinue, the
    #     roads, loans) — one ctx per title; they write nothing themselves.
    mods = fsw.month_modules(conn, _this_module(), state, title_list, render_of,
                             county_blobs, d, d_ord, today_ord,
                             {tid: t.get("military_strength", 0) for tid, t in titles.items()},
                             econ=econ)
    # An NPC lord's dishonest steward skims too (the one module step that runs for every title):
    # the skim comes off the render before any waterfall, so it is charged HERE, before the
    # household is paid out of what the chest holds (review-fix H2: charged after the wages it
    # could drive a pooled chest below nothing). Its purse credit rides the batch.
    for t in title_list:
        if t["is_player"]:
            continue
        aud = ((mods.get(t["id"]) or {}).get("outs") or {}).get("finance_audit") or {}
        _fa = fsw._mod("finance_audit")
        if aud.get("gold_delta") and _fa:
            # a steward can only steal coin that is there (fix2 E1): cut the skim, its purse
            # statement and its flag to what the chest holds
            _sk_tid = _top_tid(t["id"])
            _fa.bound_skim(aud, titles[_sk_tid]["gold"] + gold_delta[_sk_tid])
        if aud.get("gold_delta"):
            gold_delta[_top_tid(t["id"])] += int(aud["gold_delta"])
            module_stmts.extend(aud.get("stmts") or [])

    # 2) Wages per RULER (dedupe multi-title holders; charged to their
    #    highest-tier held title).
    #    The household's candles and lamp oil are charged here too.
    #    ONE WAGE SPLIT (scarcity v2.15 A, db/wages_pay.py): the bill is read once for every ruler
    #    (his named earners: councillors, herald, captain, staff, knights, envoys, attendants) and
    #    what leaves each chest is paid out - the named first, each into his own purse, the rest
    #    to the seat county's folk_d. The credits ride this month's one commit.
    from db import wages_pay as _wp
    by_holder = {}
    for t in title_list:
        if t["holder"]:
            by_holder.setdefault(t["holder"], []).append(t)
    county_forts = _county_forts(conn)
    # the rulers' seats, computed FRESH this account (review-fix M3: a connection-long cache kept a
    # duke at a fort he no longer held); published on the connection for this month's readers only
    # (ruler_ai's steward focus, the balance sim) - nothing reads it back as a cache
    npc_seats = {}
    if hasattr(conn, "__dict__"):
        conn.__dict__["_sov_title_seats"] = npc_seats
    _fort_cty = {f_: k_ for k_, f_ in county_forts.items()}

    def _hcounty(top_, held_):
        """The county a ruler's house buys in (fix2 E2): _house_county, else the county of his
        seat fort - a duke or king who holds no Count title (his county lost in war) still keeps
        house at his capital fort, as step 2a finds it. '' only when he has no county at all:
        then nothing may be debited for a county's chandlers/servants."""
        c_ = _house_county(top_, held_, demesne, render_of)
        if c_:
            return c_
        seat_ = (top_.get("_seat") or _seat_fort(conn, top_["id"]) or "") if top_.get("is_player") \
            else (_npc_seat(conn, top_, held_ or [top_], demesne, county_forts, npc_seats) or "")
        return _fort_cty.get(seat_) or ""

    wout = _wp.new_out()
    informer_credits = {}        # the covert staff's stipends reaching their payees (C6a)
    mkey_w = _month_key(d)
    wspecs, wtops = [], {}
    from db import castellans as _cs
    clords = []                # each ruler's counties and the castles beyond his seat (scarcity v2.17)
    for holder, held in sorted(by_holder.items()):
        top = _top_of.get(holder) or max(held, key=lambda t: (_TIER_ORDER.get(t["tier"], 0), t["id"]))
        wtops[holder] = (top, held)
        spec = {"holder": holder, "title": top["id"], "is_player": bool(top["is_player"]),
                "tier_n": fm.HOUSEHOLD_TIER.get(top["tier"], 2),
                "county": _hcounty(top, held), "line": {},
                "knights_billed": False, "guard_delta": 0, "guard_quota": 0}
        if top["is_player"]:
            spec["seat"] = top.get("_seat") or _seat_fort(conn, top["id"]) or ""
            _souts = (mods.get(top["id"]) or {}).get("outs") or {}
            spec["knights_billed"] = _souts.get("finance_military") is not None and bool(
                fsw._mod("finance_military"))
            for _nm in ("finance_military", "officer_missions"):
                for _l in (_souts.get(_nm) or {}).get("lines") or []:
                    for _c, _p in (_l.get("payees") or {}).items():
                        spec["line"][_c] = spec["line"].get(_c, 0) + int(_p)
            try:
                from db import captain
                spec["guard_delta"], spec["guard_quota"] = captain.watch_wage_split(
                    conn, top["id"], top["tier"], state=state)
            except Exception:
                pass
        else:
            spec["seat"] = _npc_seat(conn, top, held, demesne, county_forts, npc_seats) or ""
        _cts, _cas = _cs.castles_of(held, demesne, county_forts, spec["seat"])
        spec["counties"] = _cts
        clords.append({"holder": holder, "is_player": bool(top["is_player"]), "seat": spec["seat"],
                       "castles": _cas, "counties": _cts,
                       "fort_of": {c_: county_forts[c_] for c_ in _cts if county_forts.get(c_)}})
        wspecs.append(spec)
    # THE CASTELLANS (scarcity v2.17, db/castellans.py): each castle beyond a lord's seat has a keeper,
    # a reduced household that is billed, kept to its quota and paid, and the previous lord's guests.
    cs_plan = _cs.new_plan()
    _seat_by_holder = {c_["holder"]: c_["seat"] for c_ in clords}
    try:
        cs_plan = _cs.month_plan(conn, state, d, d_ord, mkey_w, clords, lambda h_: _seat_by_holder.get(h_, ""))
    except Exception as exc:
        print(f"[finance] castellans skipped (the castles keep their old household): {exc}")
    for spec in wspecs:
        spec["castles"] = cs_plan["castles"].get(spec["holder"], [])
    for _line in cs_plan["tidings"]:
        fsw.push_tiding(state, _line)
    try:
        wbook = _wp.read_book(conn, state, econ, wspecs)
    except Exception as exc:
        print(f"[finance] wage book unread (the old bill stands, nobody is paid): {exc}")
        wbook = {}
    # THE PORTIONS (scarcity v2.15 F, db/portions.py): the kin of every house, read once for the world.
    # A kinsman's wage (the book above) counts against what he expects.
    import time as _time
    _pt0 = _time.perf_counter()
    _pcid = _one(conn, "MATCH (p:Character) WHERE 'Player' IN p.roles RETURN p.id ORDER BY p.id LIMIT 1")
    pout = _pt.new_out(_pcid[0] if _pcid else None)
    try:
        # {kinsman: {employer: pence}}: only the wage his OWN house head pays counts against his portion
        # (a brother serving another lord is paid by that lord and still draws his portion from home -
        # v2.14 #3 "each station pays its own man"; comb b6). portions._wage_from picks the head's.
        _wmap = {}
        for _wh, _pl in wbook.items():
            for _c, _e in _pl["named"].items():
                _by = _wmap.setdefault(_c, {})
                _by[_wh] = _by.get(_wh, 0) + int(_e["due"]) + int(_e["line"])
        pbook = _pt.read_book(conn, state, d, wages=_wmap)
    except Exception as exc:
        print(f"[finance] portions unread (the kin draw nothing this month): {exc}")
        pbook = {"d": d, "plans": {}, "no_head": {}}
    pout["ms"] = (_time.perf_counter() - _pt0) * 1000.0      # the step's own time: the read here, the settling in portions
    for holder, held in sorted(by_holder.items()):
        top, held = wtops[holder]
        tier_n = fm.HOUSEHOLD_TIER.get(top["tier"], 2)
        wages, heads = _wage_quota(tier_n)
        plan = wbook.get(holder)
        # The herald is an office with a wage, billed ONLY while one is seated.
        herald_w = plan["herald_w"] if plan else herald_wage(conn, holder)
        wages += herald_w
        # the souls the quota never counted (chancellor, spymaster, pages, envoys...) are billed,
        # and a named soul who fills a quota slot is simply no longer part of the unnamed rest
        wages += int(plan["adjust"]) if plan else 0
        lights = fm.lighting_cost(tier_n, d.month)
        top["_wplan"] = plan
        if top["is_player"]:
            # The retinue module bills the sworn knights itself (finances II):
            # the quota's knight wage comes off here so nobody is paid twice.
            # A player's charges are paid down the waterfall in step 3, not
            # subtracted here.
            mil = fsw._mod("finance_military")
            if mil and (mods.get(top["id"]) or {}).get("outs", {}).get("finance_military") is not None:
                wages -= int(mil.quota_knight_wage(tier_n))
            try:
                from db import captain
                wages += int(captain.watch_wage_delta(conn, top["id"], top["tier"], state=state))
            except Exception:
                pass
        else:
            # The NPC household by means (macro-economy M1.2).
            wages, lights, top["_cust"], table = _npc_household(
                state, top, demesne.get(top["id"]), wages, herald_w, lights,
                intake=int(income_of.get(holder, 0)))
            top["_table"] = table
            ren_d = int(_fpol.TABLE_RENOWN.get(table, 0))
            if ren_d:
                ren = state.setdefault("renown", {})
                ren[top["id"]] = int(ren.get(top["id"], 0)) + ren_d
            # THE HOUSEHOLD IS PAID OUT OF WHAT THE CHEST HOLDS (review-fix H2, 10-25), as the player's
            # waterfall pays it: it was debited in full whatever the chest held, and ruler_ai.solvency
            # then lifted the shortfall back (coin made from nothing) as a debt owed to nobody. Now
            # the bill is the month's wages plus the back wages owed to the men still in his pay (the
            # debt to his own men is the first call on his purse); the pooled chest pays what it can,
            # and what it cannot is ARREARS owed to the named men (wages_pay.settle_household), who
            # think the less of him for it. npc_debt reads his distress off those arrears.
            _pool = _pool_left(held, gold_delta)
            _back = 0
            if plan:
                _arr = state.get("wage_arrears") or {}
                _back = sum(int(_r.get("owed") or 0) for _c, _r in sorted(_arr.items())
                            if isinstance(_r, dict) and _r.get("by") == holder and _c in plan["named"])
            _paid_w = min(int(wages) + _back, _pool)
            top["_wshort"] = max(0, int(wages) - _paid_w)
            _paid_w = _pool_debit(held, gold_delta, top["id"], _paid_w)
            # the candles and lamp oil come out of what is left (v2.15 B: bought of the seat
            # county's chandlers); a chest that cannot light the hall goes dark
            lights = _pool_debit(held, gold_delta, top["id"], min(int(lights), max(0, _pool - _paid_w)))
            _hc_l = _hcounty(top, held)
            if lights > 0 and not _hc_l:
                # no county at all to buy the candles in: nothing is debited (fix2 E2; the credit
                # was dropped and the pence burned every month)
                gold_delta[top["id"]] += lights
                lights = 0
            _folk_add(folk_credit, _hc_l, lights)
            if not plan and _paid_w > 0:
                # no wage book this month: the wages paid reach the seat county's servants unnamed
                _hc0 = _hcounty(top, held)
                if _hc0:
                    _folk_add(folk_credit, _hc0, _paid_w)
                else:
                    gold_delta[top["id"]] += _paid_w     # nobody to pay: the coin stays in the chest
            if plan:
                # what left the chest is paid out: the named first, the rest to the seat county
                _rem = _wp.settle_household(plan, _paid_w, state, mkey_w, wout)
                if _rem > 0:
                    # the unnamed share spreads across ALL his lands (scarcity v2.17): each castle's
                    # unfilled places to its county, the rest by population
                    _hc = _hcounty(top, held)
                    _sp = _wp.split_remainder(plan, _rem, _people_of(econ, plan), float(top.get("_wscale") or 1.0))
                    for _fc, _fn in sorted(_sp.items()):
                        _folk_add(folk_credit, _fc, _fn)
                    _left = _rem - sum(_sp.values())
                    if _left > 0:
                        if _hc:
                            _folk_add(folk_credit, _hc, _left)
                        else:
                            gold_delta[top["id"]] += _left   # no county to pay: the coin stays in the chest
            # the head's kin live on his portion (scarcity v2.15 F): paid out of what is left of his chest
            _pplan = pbook["plans"].get(holder)
            if _pplan and _pplan["kin"] and not _pplan["is_player"]:
                from db import ruler_ai as _ra_pt
                # a retrenching head (step 'portions') pays pro rata to how full his chest is
                _avail_pt = _ra_pt.retrenched_portions_avail(state, top["id"], _pool_left(held, gold_delta))
                _pd = _pt.settle(
                    _pplan, _avail_pt, state, mkey_w, pout,
                    wscale=float(top.get("_wscale") or 1.0))
                _pdt = _pool_debit(held, gold_delta, top["id"], _pd)
                if _pdt < _pd:    # cannot happen (settle is bounded by the pool); never a mint if it did
                    gold_delta[top["id"]] -= (_pd - _pdt)
            wages = _paid_w        # what the chest paid (the AI and the debt ladder read the household so)
        top["_wages"] = wages
        top["_heads"] = heads
        top["_lights"] = lights
        top["_is_top"] = True

    # 2a) NPC barns: seed the holder's top-title seat barn, strike the in-kind
    #     renders of his held counties into it, and feed his household BEFORE
    #     ruler_ai.month so the AI decides on this month's barn and any food
    #     it gives away is not clawed back by the render.
    struck_forts = set()
    # county_forts / npc_seats: read before the wages (step 2), where the household is found
    food_keep_order = [g for g in reversed(_ecat.EAT_ORDER) if _ecat.is_food(g)]
    fort_county = {f: k for k, f in county_forts.items()}     # a seat fort's county (the court's table)
    from db import econ_step as _estep_c
    _ctmap_c = _estep_c._county_titles_map(conn)     # {county: its Count title}, for the court table's dues
    from db import merchant_travel as _mtr_c         # (charter_mult: a chartered market takes bigger dues)

    for t in title_list:
        if t["is_player"] or not t.get("holder"):
            continue
        top = _top_of.get(t["holder"]) or t
        if t["id"] != top["id"] or top.get("is_player"):
            continue
        seat = _npc_seat(conn, top, by_holder.get(t["holder"], [t]), demesne, county_forts, npc_seats)
        if seat and seat not in struck_forts:
            struck_forts.add(seat)
            barns = econ.setdefault("barns", {})
            if seat not in barns:
                tier_n = fm.HOUSEHOLD_TIER.get(top["tier"], 2)
                seed = fm.LARDER_SEED_BASE + fm.LARDER_SEED_PER_TIER * int(tier_n)
                barns[seat] = ({"grain_sack": round(float(seed) / 25.0, 2)}
                               if seed > 0 else {})
            # scarcity v2.17: each county's render in kind stays in THAT county's own castle barn (it was
            # all hauled to the top seat's, and a lesser county starved with its lord's barn full);
            # a county with no castle keeps it in its store. The seat eats its own county's.
            _sales = {}                # barn fort -> the county it sells to (v2.19, below)
            _corvee_mk = _month_key((d.replace(day=1) - datetime.timedelta(days=1)) if d.day == 1 else d)
            _fw_npc = fsw._mod("finance_works")
            for ht in by_holder.get(t["holder"], [t]):
                hr = render_of.get(ht["id"])
                if not hr or hr.get("occupied"):
                    continue
                cid = hr.get("county") or ""
                kind_in = int(hr.get("kind") or 0)
                if cid and kind_in > 0 and _fw_npc and isinstance(county_blobs.get(cid), dict):
                    _cblob = county_blobs[cid]
                    _wk = _fw_npc.works_of(_cblob)
                    if _corvee_mk in _wk["corvee_months"] or _wk.get("corvee_month") == _corvee_mk:
                        kind_in = int(round(kind_in * float(_fw_npc.CORVEE_LARDER_MULT)))
                        _wk["corvee_months"] = [m for m in _wk["corvee_months"] if m != _corvee_mk]
                        _cblob["works"] = _wk
                        module_stmts.append(("MATCH (l:LocationNode {id: $id}) SET l.blob = $b",
                                             {"id": cid, "b": json.dumps(_cblob)}))
                dest = seat if ht["id"] == top["id"] else _cs.render_dest(
                    cid, fort_county.get(seat) or "", seat, county_forts)
                _cut = bool((dest and _econ.is_fort_besieged(econ, dest))
                            or (cid and _econ.is_siege_cut(econ, cid)))
                if dest and cid and not _cut and kind_in > 0 and not _econ.edict_active(econ, cid, "remit", d_ord):
                    _cs.strike_kind(econ, cid, kind_in, dest, food_keep_order)
                # the lord's mill keeps its sixteenth of the grain ground (v2.19 G): the same barn as the render
                if dest and cid and not _cut and not _econ.edict_active(econ, cid, "remit", d_ord):
                    _cs.strike_multure(econ, cid, dest, mkey_r)
                if dest and cid and not _cut:
                    _sales.setdefault(dest, fort_county.get(dest) or cid)
            if not _econ.is_fort_besieged(econ, seat):
                try:
                    from db import estate_yields as _ey_n
                    _ey_n.strike_estate_larder(conn, econ, seat, fort_county.get(seat) or "", mkey_r)
                except Exception as exc:
                    print(f"[finance] estate larder skipped ({seat}): {exc}")
            # THE BARNS SOLD AT MARKET (v2.19): his steward sells what each barn holds above a year of its
            # household's eating to the barn's county; the folk's coin reaches his chest (castellans.sell_surplus)
            _sell_barns(conn, state, econ, titles, _ctmap_c, top, t["holder"], _sales,
                        _barn_heads(top, cs_plan["castles"].get(t["holder"]), seat), _cs.BARN_RESERVE_MONTHS,
                        _fpol.policy_of(state, top["id"]).get("focus") == "stores", mkey_r,
                        folk_taken, gold_delta, income_of, seed_info_fn=_seed_info_fn, top_of=_top_of)
            seat_heads = int(top.get("_heads") or 0)
            if not _econ.is_fort_besieged(econ, seat):
                eats = seat_heads * fm.EAT_DAYS_PER_HEAD_M
                eaten = _econ.barn_eat(econ, seat, eats) if eats > 0 else 0
                _set_shortfall(state, seat, max(0, eats - eaten))
            else:
                _set_shortfall(state, seat, 0)
            _cs.castles_eat(econ, [c_ for c_ in (cs_plan["castles"].get(t["holder"]) or [])
                                   if not _econ.is_fort_besieged(econ, c_.get("fort"))])
            # The court eats (scarcity v2.5): draws cellar drinks from barn first, then real county stock.
            _tbl = str(top.get("_table") or "customary")
            _cc = (fort_county.get(seat) or (demesne.get(top["id"]) or {}).get("county")
                   or (render_of.get(top["id"]) or {}).get("county") or "")
            if _cc:
                _cres = _estep_c.court_table_draw(
                    econ, _cc, _tbl, seat_heads, d.month,
                    scale=min(2.0, max(0.35, float(top.get("_wscale") or 1.0))),
                    purse_d=_pool_left(by_holder.get(t["holder"], [t]), gold_delta),   # his pooled chest
                    month_key=_month_key(d), price_drawn=True, fort_id=seat)
                if _cres["cost_d"]:
                    _pool_debit(by_holder.get(t["holder"], [t]), gold_delta, top["id"], int(_cres["cost_d"]))
                    _folk_add(folk_credit, _cc, _cres["cost_d"])   # bought at the market (v2.15 B)
                if _cres.get("drew_d"):
                    # the ale and cloth the table drew were the folk's (v2.19 P3): the chest pays them for
                    # it, the Count taking his dues
                    _chest, _tof, _dt, _dd = _court_bill(titles, _ctmap_c, _cc, t["holder"], _cres["drew_d"],
                                                              _mtr_c.charter_mult(econ, _cc))
                    _took = _pool_debit(by_holder.get(t["holder"], [t]), gold_delta, top["id"], _chest)
                    if _took < _chest and _chest > 0:
                        _dd = _dd * _took // _chest
                        _tof = _took - _dd
                    _folk_add(folk_credit, _cc, _tof)
                    if _dt and _dd > 0:
                        gold_delta[_top_tid(_dt)] += _dd
                        _dh = (titles.get(_dt) or {}).get("holder")
                        if _dh:
                            income_of[_dh] = income_of.get(_dh, 0) + _dd
                if _cres["forfeit"]:
                    _ren = state.setdefault("renown", {})
                    _ren[top["id"]] = int(_ren.get(top["id"], 0)) - int(_fpol.TABLE_RENOWN.get(_tbl, 0))

    # 2b) The ruler AI (Realm Statecraft wave 3): every NPC ruler's tax,
    #     works, arms share and council review, pure in memory - it writes
    #     only gold_delta, the shared county blobs and finance_state, all
    #     saved by this month's one commit. Its after-commit work (arms,
    #     council swaps) runs in 4c.
    #     SOVEREIGN_RULER_AI_OFF=1 skips the step whole (the decade bisect's
    #     switch: the finance month exactly as it was before wave 3).
    ai_res = None
    try:
        from db import ruler_ai
        if not ruler_ai.AI_OFF:
            ai_res = ruler_ai.month(conn, {
                "titles": titles, "lieges": lieges, "demesne": demesne,
                "gold_delta": gold_delta, "county_blobs": county_blobs,
                "module_stmts": module_stmts, "state": state, "econ": econ,
                "day": d, "today_ord": today_ord,
                # the NPC tallage (v2.19 P3) is struck in memory through the month's own tallies
                "folk_taken": folk_taken, "tallage_paid": tallage_paid, "render_of": render_of})
            for _ktid, _kw in sorted(((ai_res or {}).get("knight_wages") or {}).items()):
                if _ktid in titles and int(_kw or 0) > 0:
                    titles[_ktid]["_wages"] = int(titles[_ktid].get("_wages") or 0) + int(_kw)
        else:
            # the AI is off: the player's own chance finds still run (his lands' luck, not an NPC's step)
            ruler_ai.player_chance_finds(conn, {
                "titles": titles, "demesne": demesne, "county_blobs": county_blobs,
                "state": state, "day": d})
    except Exception as exc:
        print(f"[finance] ruler AI month skipped: {exc}")
        ai_res = None

    # 3) Apply per player title: larder, grain, ledger lines. NPC realms are
    #    bulk gold deltas only (including market dues from incoming trains).
    trains_mod = fsw._mod("merchant_travel")
    letter_groups = {}
    _p_arrears_hit = set()
    _p_seen_tops = set()
    _p_top_lines = {}

    for t in title_list:
        if not t["is_player"]:
            continue        # an NPC's dues were credited in step 1a
        r = render_of.get(t["id"])
        dues = 0
        if trains_mod and hasattr(trains_mod, "take_dues"):
            try:
                dues = int(trains_mod.take_dues(state, t["id"]))
                dues = int(round(dues * _fpol.focus_dues_mult(
                    state, (_top_of.get(t.get("holder")) or t)["id"])))
            except Exception:
                dues = 0
        pcounty = (r or {}).get("county")
        lines = []
        title_label = fm.account_title(d)
        rec = mods.get(t["id"]) or {}
        outs = rec.get("outs") or {}
        aud = outs.get("finance_audit") or {}
        _fa = fsw._mod("finance_audit")
        _ptop_tid = _top_tid(t["id"])
        _ptop_gold = titles[_ptop_tid]["gold"]
        if (aud.get("flags") or {}).get("skim") and _fa:
            # a steward can only steal coin that is there (fix2 E1): the skim, its purse
            # statement and the flag the deed is recorded from are cut to what the chest holds
            _fa.bound_skim(aud, _ptop_gold + gold_delta[_ptop_tid])
        skim = (aud.get("flags") or {}).get("skim")
        if skim and r:
            skim["real_coin"] = int(r["coin"])      # cases C3: the trail's real render
        pol_flags = (outs.get("finance_policy") or {}).get("flags") or {}
        if r:
            if r.get("occupied"):
                lines.append({"label": f"Render of {t['name'].replace('County of ', '')}"
                                       " — held by the enemy (nothing rendered)",
                              "amount": 0})
            else:
                # The book is the steward's account: a skim is simply not in it.
                shown = r["coin"] - (int(skim["pence"]) if skim else 0)
                lines.append({"label": f"Render of {t['name'].replace('County of ', '')}"
                                       f" — {_harvest_word(r['harvest'])} "
                                       f"({r['rate']} rate)",
                              "amount": shown})
            if r.get("survey"):
                # the steward's survey this month (v2.19 P3): a book note, no pence of its own
                lines.append({"label": (_fpol.survey_line(r["survey"])
                                        + f" (the customary render now stands at {r['survey_mult']:.2f} of the old)"),
                              "amount": 0})
            if r.get("short_d"):
                # a book note, no pence of its own: the render above is what was gathered (review-fix B1)
                lines.append({"label": (f"The reeves could not gather {fm.fmt_lsd(int(r['short_d']))} of the "
                                        f"{fm.fmt_lsd(int(r['due_d']) + int(r.get('mine_d') or 0))} due: "
                                        "the commons had not the coin"),
                              "amount": 0})
            if r.get("wants_mod"):
                # a book note, no pence of its own: the workshops' output carries it (not the render, not a wage)
                lines.append({"label": (f"The townsfolk are {'content' if r['wants_mod'] < 0.1 else 'well content'}"
                                        f" (their workshops turn out {int(round(r['wants_mod'] * 100)):+d}% for it)"),
                              "amount": 0})
            if r.get("drain", {}).get("lost") or r.get("ride"):
                # Roads, grumbling and "the reeves keep back" (graft) - the graft only as the
                # steward would report it (council_intel; scarcity v2.11 point 5). A county whose
                # render RIDES has its robberies and skims here even when the drain lost nothing.
                try:
                    from db import council_intel as _ci
                    lines.extend(_ci.drain_lines(conn, state, t, r,
                                                 county_blobs.get(r.get("county")) or {},
                                                 d_ord, fm))
                except Exception as exc:
                    # No fallback line: the old total carried the graft, which only the
                    # steward may report.
                    print(f"[finance] loss lines skipped ({t['id']}): {exc}")
            if r.get("gaged_d"):
                lines.append({"label": "To the creditor, for the debt (the gage)",
                              "amount": -int(r["gaged_d"])})
            if r["tribute"]:
                lines.append({"label": "Tribute owed to your liege",
                              "amount": -r["tribute"]})
        # Market dues from the trains that came in at this county's market (legacy: trains no
        # longer queue dues - the county keeps them out of what it pays; an old save's queue
        # drains here once).
        if dues:
            gold_delta[_ptop_tid] += dues
            lines.append({"label": "Market dues from the trains that came in",
                          "amount": dues})
        # Trade pays its way: what the title's chest paid for goods (its wains, cogs, sponsored trains)
        # and was paid for goods it sold this month, and the market dues it took on its county's trade
        # (v2.19 B) - book notes, the coin moved when each train, wain or cog loaded or came in (the
        # purse ledger has each line).
        if trains_mod and hasattr(trains_mod, "strike_trade_month"):
            try:
                _tm = trains_mod.strike_trade_month(state, t["id"])
                if _tm.get("in_d"):
                    _n = _tm["in_lots"]
                    lines.append({"label": f"Goods bought at market: {_n:g} {'lot' if _n == 1 else 'lots'}, "
                                           f"{fm.fmt_lsd(int(_tm['in_d']))}",
                                  "amount": 0})
                if _tm.get("out_d"):
                    lines.append({"label": f"Goods sold abroad: {fm.fmt_lsd(int(_tm['out_d']))}",
                                  "amount": 0})
                if _tm.get("dues_d"):
                    # v2.19 B: the market is the folk's; the lord takes his dues on what it sells and buys
                    lines.append({"label": f"Market dues on your county's trade: {fm.fmt_lsd(int(_tm['dues_d']))}",
                                  "amount": 0})
            except Exception as exc:
                print(f"[finance] trade lines skipped ({t['id']}): {exc}")
        if skim:
            gold_delta[_ptop_tid] -= int(skim["pence"])
            module_stmts.extend(aud.get("stmts") or [])
            if skim.get("alibi_text"): lines.append({"label": f"Steward's note: {skim['alibi_text']}", "amount": 0})
        if r and not r.get("occupied") and _fa and pcounty:
            try:
                _cf = _fa.plan_commodity_skim(
                    conn, state, econ, t, t.get("_seat") or "", pcounty, mkey_r, d_ord, h01,
                    folk_taken={k: folk_taken.get(k, 0) + extra_folk_taken.get(k, 0) for k in set(folk_taken) | set(extra_folk_taken)})
                if _cf:
                    extra_folk_taken[_cf["county_id"]] = extra_folk_taken.get(_cf["county_id"], 0) + int(_cf["pence"])
                    module_stmts.append(("MATCH (c:Character {id: $cid}) SET c.gold = coalesce(c.gold, 0) + $d",
                                         {"cid": _cf["cid"], "d": int(_cf["pence"])}))
                    if _cf.get("from_barn") and t.get("_seat"):
                        ledger_creates.append(("larder", t["_seat"], _econ.barn_food_pd(econ, t["_seat"])))
                    lines.append({"label": f"Steward's note: {_cf['alibi_text']}", "amount": 0})
                    comm_skims.append((t, _cf, t.get("_seat") or "", pcounty))
            except Exception as exc:
                print(f"[finance] commodity skim skipped ({t['id']}): {exc}")
        # Tribute received from vassals:
        trib_in = sum(rr["tribute"] for tid2, rr in render_of.items()
                      if lieges.get(tid2) == t["id"] and rr["tribute"])
        # ...and what a vassal Duke/King's pooled purse sent up (M1.1)
        trib_in += sum(a for _tid2, (a, lt2) in tribute_up_of.items() if lt2 == t["id"])
        if trib_in:
            lines.append({"label": "Tribute from your vassals", "amount": trib_in})
        wages = t.get("_wages") or 0
        heads = t.get("_heads") or 0
        lights = t.get("_lights") or 0
        # The waterfall (finances II): debt → household → retinue → works →
        # drill → repairs → alms; the first short step takes what is left.
        charges = fsw.charges_of(outs, wages, lights,
                                 float(pol_flags.get("board_mult", 1.0)),
                                 float(pol_flags.get("lighting_mult", 1.0)))
        # The kin of the house live on a portion (scarcity v2.15 F, G): a charge of its own, paid
        # right after the household and the retinue and before the lord's own projects.
        _pplan = pbook["plans"].get(t.get("holder")) if t.get("_is_top") else None
        if _pplan and _pplan["kin"]:
            # (a charge of 0 still goes down the waterfall: the kin's mood and opinion are struck by it)
            _at = max([i + 1 for i, c_ in enumerate(charges) if c_[0] in ("debt", "household", "retinue")]
                      or [0])
            charges.insert(_at, ("portions", "Portions to the kin of the house",
                                 _pt.total_due(_pplan, state), {"portions": True}))
        available = max(0, _ptop_gold + gold_delta[_ptop_tid])
        paid_by, paid_by_key, short = {}, {}, []
        for step, label, pence, src in charges:
            pay = min(available, int(pence))
            available -= pay
            if pay < pence:
                short.append(step)
            paid_by[step] = paid_by.get(step, 0) + pay
            if step == "debt" and src and src.get("key"):
                paid_by_key[src["key"]] = pay       # the loan this line serves
            gold_delta[_ptop_tid] -= pay
            if pay and src and src.get("marshal_skim"):
                _ms = dict(src["marshal_skim"], pence=int(pay),
                           reported_d=int(src["marshal_skim"].get("real_d") or 0) + int(pay))
                module_stmts.append(("MATCH (c:Character {id: $cid}) SET c.gold = coalesce(c.gold, 0) + $d",
                                     {"cid": _ms["cid"], "d": int(pay)}))
                marshal_skims_paid.append((t, _ms, t.get("_seat") or _seat_fort(conn, _ptop_tid) or "",
                                           pcounty or _hcounty(t, by_holder.get(t.get("holder"), [t]))))
            # What was paid to the household's own people reaches them (scarcity v2.15 A): the
            # wages to the named earners and the rest to the seat county's folk; the retinue and
            # the envoys' stipends to the men they name; the drill and the companies' pay to the
            # county's folk. `refund` is coin that had no one to go to: it stays in the chest.
            refund = 0
            if step == "portions":
                _pt.settle(_pplan, pay, state, mkey_w, pout)        # pay <= what is due: debit == credit
            _wplan = wbook.get(t.get("holder")) if t.get("_is_top") else None
            if _wplan:
                _rem = None
                if step == "household" and label is None:
                    _rem = _wp.settle_household(_wplan, pay, state, mkey_w, wout)
                elif src and src.get("payees"):
                    _rem = _wp.settle_line(_wplan, src["payees"], pay, state, mkey_w, wout)
                elif pay and (step == "drill" or (src or {}).get("folk")):
                    _rem = pay
                if _rem:
                    _hc = _hcounty(t, by_holder.get(t.get("holder"), [t]))
                    _sp = {}
                    if step == "household" and label is None:
                        # the unnamed share spreads across ALL his lands (scarcity v2.17)
                        _sp = _wp.split_remainder(_wplan, _rem, _people_of(econ, _wplan), 1.0)
                        for _fc, _fn in sorted(_sp.items()):
                            _folk_add(folk_credit, _fc, _fn)
                    _left = int(_rem) - sum(_sp.values())
                    if _left > 0:
                        if _hc:
                            _folk_add(folk_credit, _hc, _left)
                        else:
                            refund = int(_left)
                            gold_delta[_ptop_tid] += refund
            if pay and src and src.get("informer_payees"):
                # the spymaster's covert wages reach the men they name (informers, agents), each a
                # module statement; what a dead payee could not take comes back to the chest
                try:
                    from db import spy_staff as _sp_wf
                    _iref = _sp_wf.settle_payees_line(
                        conn, state, src, pay, mkey_w, module_stmts, informer_credits)
                except Exception as exc:
                    print(f"[finance] spy stipends skipped: {exc}")
                    _iref = pay          # unpaid: the coin stays in the chest
                if _iref and _iref > 0:
                    refund += int(_iref)
                    gold_delta[_ptop_tid] += int(_iref)
            # What was paid to local tradesfolk reaches their county's folk_d (scarcity v2.15 B):
            # the lights to the chandlers of the house's county, the upkeep of the works to the
            # masons of the works' county, the alms to the poor of each county.
            if pay and label == "lights":
                _hc_l = _hcounty(t, by_holder.get(t.get("holder"), [t]))
                if _hc_l:
                    _folk_add(folk_credit, _hc_l, pay)
                else:
                    # no county at all to buy the candles in: nothing is debited (fix2 E2)
                    refund = int(pay)
                    gold_delta[_ptop_tid] += refund
            elif pay and step in ("repairs", "alms"):
                for _fc, _fn in _folk_split(src, pay, (r or {}).get("county") or "").items():
                    _folk_add(folk_credit, _fc, _fn)
            if label is None:
                label = f"Wages: the household ({heads} souls at board)"
            elif label == "lights":
                label = "Candles, tallow and lamp oil"
            if pay or pence:
                lines.append({"label": label + ("" if pay == pence else " — short"),
                              "amount": -(pay - refund)})
        state.setdefault("expenses_est", {})[t["id"]] = int(sum(c[2] for c in charges))
        loans_mod = fsw._mod("finance_loans")
        if loans_mod and "finance_loans" in outs and hasattr(loans_mod, "settle"):
            # settle credits the creditors and reduces the balances — its
            # statements ride the month's batch with the charge that paid them.
            try:
                settled = loans_mod.settle(conn, state, t, paid_by_key, econ_st=econ) or {}
                module_stmts.extend(settled.get("stmts") or [])
                for _cc, _cn in sorted((settled.get("church_credit") or {}).items()):
                    _folk_add(church_credit, _cc, _cn)
                for line in settled.get("tidings") or []:
                    fsw.push_tiding(state, line)
            except Exception as exc:
                print(f"[finance] loans settle FAILED ({t['id']}): {exc}")
        for name in ("finance_works", "finance_policy", "finance_military", "finance_loans"):
            module_stmts.extend((outs.get(name) or {}).get("stmts") or [])
        # Larder: all in-kind renders of a holder's held counties go to ONE
        # barn — the seat fort of the holder's TOP title (_top_of). That fort
        # is struck once a month; the household's heads (top["_heads"]) and
        # finance_military's larder_days eat there. A non-top county fort gets
        # nothing and eats nothing.
        top = _top_of.get(t.get("holder")) or t
        seat = top.get("_seat") or _seat_fort(conn, top["id"])
        if t["id"] == top["id"] and seat and seat not in struck_forts:
            struck_forts.add(seat)
            tier_n = fm.HOUSEHOLD_TIER.get(top["tier"], 2)
            larder_of(conn, seat, tier_n, econ=econ)
            moved_pd = 0.0
            multure_sacks = 0.0
            _sales = {}                # barn fort -> the county it sells to (v2.19, below)
            food_keep_order = [g for g in reversed(_ecat.EAT_ORDER) if _ecat.is_food(g)]
            for ht in by_holder.get(t.get("holder"), [t]):
                hr = render_of.get(ht["id"])
                if not hr or hr.get("occupied"):
                    continue
                ht_outs = (mods.get(ht["id"]) or {}).get("outs") or {}
                wflags = (ht_outs.get("finance_works") or {}).get("flags") or {}
                kind_in = int(hr["kind"])
                if hr.get("county") in (wflags.get("larder_mult_counties") or []):
                    kind_in = int(round(kind_in * float(wflags.get("larder_mult", 1.0))))
                cid = hr.get("county") or ""
                # The in-kind render moves FOOD goods only from the county store into the barn on the
                # old larder scale (kind pence = kind person-days at GRAIN_PENCE_PER_DAY = 1), in
                # EAT_ORDER-reverse keeping order (grain first, then salt fish, flour...). Scarcity
                # v2.17: into THAT county's own castle barn (the seat's for the house county); a county
                # with no castle keeps it in its store (it was all hauled to the seat's barn).
                dest = seat if ht["id"] == top["id"] else _cs.render_dest(
                    cid, fort_county.get(seat) or "", seat, county_forts)
                _cut = bool((dest and _econ.is_fort_besieged(econ, dest))
                            or (cid and _econ.is_siege_cut(econ, cid)))
                if dest and cid and not _cut and kind_in > 0 and not _econ.edict_active(econ, cid, "remit", d_ord):
                    moved_pd += _cs.strike_kind(econ, cid, kind_in, dest, food_keep_order)
                # THE MULTURE (v2.19 G): the lord's mill keeps a sixteenth of the grain it ground for the
                # county, into the same barn; the book shows it beside the render in kind
                if dest and cid and not _cut and not _econ.edict_active(econ, cid, "remit", d_ord):
                    multure_sacks += _cs.strike_multure(econ, cid, dest, mkey_r)
                if dest and cid and not _cut:
                    _sales.setdefault(dest, fort_county.get(dest) or cid)
            estate_lines = []
            if not _econ.is_fort_besieged(econ, seat):
                try:
                    from db import estate_yields as _ey_p
                    _ey_res = _ey_p.strike_estate_larder(
                        conn, econ, seat, fort_county.get(seat) or (r or {}).get("county") or "", mkey_r)
                    estate_lines = list((_ey_res or {}).get("lines") or [])
                except Exception as exc:
                    print(f"[finance] estate larder skipped ({seat}): {exc}")
            # THE BARNS SOLD AT MARKET (v2.19): only on the lord's standing order (finance_policy "barn_sales":
            # keep sells nothing, the default); his steward sells the food above that many months of each
            # barn's household to its county, the folk's coin reaching the chest
            _bpol = _fpol.policy_of(state, top["id"])
            _bmonths = int(_fpol.BARN_SALE_MONTHS.get(_bpol.get("barn_sales"), 0))
            sold_sacks, sold_d = 0.0, 0
            if _bmonths > 0:
                _pending_folk = {k: folk_taken.get(k, 0) + extra_folk_taken.get(k, 0) for k in set(folk_taken) | set(extra_folk_taken)}
                sold_sacks, sold_d = _sell_barns(
                    conn, state, econ, titles, _estep_c._county_titles_map(conn), top, t.get("holder"), _sales,
                    _barn_heads(top, cs_plan["castles"].get(t.get("holder")), seat), _bmonths,
                    _bpol.get("focus") == "stores", mkey_r, _pending_folk, gold_delta, income_of,
                    seed_info_fn=_seed_info_fn, top_of=_top_of)
            seat_heads = int(top.get("_heads") or 0)
            seat_mil_days = int(
                (((mods.get(top["id"]) or {}).get("outs") or {})
                 .get("finance_military") or {}).get("flags", {}).get("larder_days", 0)
            )
            if not _econ.is_fort_besieged(econ, seat):
                eats = seat_heads * fm.EAT_DAYS_PER_HEAD_M + seat_mil_days
                eaten = _econ.barn_eat(econ, seat, eats)
                short_pd = max(0, int(eats - eaten))
                if short_pd > 0:
                    seat_cid = fort_county.get(seat) or (r or {}).get("county") or ""
                    grain_cost, short_pd = _buy_real_shortfall(
                        econ, seat_cid, food_keep_order, short_pd, max(0, t["gold"] + gold_delta[t["id"]]))
                    if grain_cost > 0:
                        gold_delta[t["id"]] -= grain_cost
                        _folk_add(folk_credit, seat_cid, grain_cost)
                        lines.append({"label": "Bought grain against a thin larder"
                                               + (" — short" if short_pd > 0 else ""),
                                      "amount": -grain_cost})
                    elif short_pd > 0:
                        lines.append({"label": "The larder ran dry and no grain could be bought — short",
                                      "amount": 0})
                _set_shortfall(state, seat, short_pd)
            else:
                _set_shortfall(state, seat, 0)
            _cs.castles_eat(econ, [c_ for c_ in (cs_plan["castles"].get(t.get("holder")) or [])
                                   if not _econ.is_fort_besieged(econ, c_.get("fort"))])
            # The court eats (scarcity v2.5): draws cellar drinks from barn first, then real county stock.
            _tbl = str(_fpol.policy_of(state, top["id"]).get("table", "customary"))
            _cc = (fort_county.get(seat) or (render_of.get(top["id"]) or {}).get("county") or "")
            if _cc:
                _cres = _estep_c.court_table_draw(
                    econ, _cc, _tbl, seat_heads, d.month, scale=1.0,
                    purse_d=max(0, t["gold"] + gold_delta[t["id"]]), month_key=_month_key(d),
                    price_drawn=True, fort_id=seat)
                if _cres["cost_d"]:
                    gold_delta[t["id"]] -= int(_cres["cost_d"])
                    _folk_add(folk_credit, _cc, _cres["cost_d"])   # bought at the market (v2.15 B)
                    lines.append({"label": "Wine, spices and furs bought in for the table",
                                  "amount": -int(_cres["cost_d"])})
                if _cres.get("drew_d"):
                    # the ale and cloth drawn were the county's folk's (v2.19 P3): the table pays them,
                    # the Count taking his market dues
                    _chest, _tof, _dt, _dd = _court_bill(titles, _estep_c._county_titles_map(conn), _cc,
                                                         t.get("holder"), _cres["drew_d"],
                                                         _mtr_c.charter_mult(econ, _cc))
                    _chest = min(_chest, max(0, t["gold"] + gold_delta[t["id"]]))
                    if _chest < int(_cres["drew_d"]) and _dt:
                        _dd = _dd * _chest // max(1, int(_cres["drew_d"]))
                    _tof = _chest - (_dd if _dt else 0)
                    gold_delta[t["id"]] -= _chest
                    _folk_add(folk_credit, _cc, _tof)
                    if _dt and _dd > 0:
                        gold_delta[_top_tid(_dt)] += _dd
                    if _chest:
                        lines.append({"label": "Ale and cloth for the table, bought of the county's folk",
                                      "amount": -int(_chest)})
                if _cres["forfeit"]:
                    # pol.apply_flags adds the lordly renown after the commit; take it back here
                    _ren = state.setdefault("renown", {})
                    _ren[top["id"]] = int(_ren.get(top["id"], 0)) - int(_fpol.TABLE_RENOWN.get(_tbl, 0))
                    lines.append({"label": "The table fell short of its wine and spices; "
                                           "the lordly name goes unearned", "amount": 0})
            new_larder = _econ.barn_food_pd(econ, seat)
            lines.append({"label": f"The larder stands {fm.larder_band(new_larder)}"
                                   f" ({int(round(moved_pd))} person-days of food rendered in kind)",
                          "amount": 0})
            if multure_sacks >= 0.5:
                lines.append({"label": f"The mill's multure: {int(round(multure_sacks))} sacks to your barn",
                              "amount": 0})
            for _el in estate_lines:
                lines.append({"label": _el, "amount": 0})
            if sold_d > 0:
                # fixed narration; the coin is real (the folk paid it, less the Count's dues where he is another)
                lines.append({"label": f"Your steward sold {int(round(sold_sacks))} sacks of grain from your barns "
                                       f"at market for {fm.fmt_lsd(int(sold_d))}",
                              "amount": int(sold_d)})
            ledger_creates.append(("larder", seat, new_larder))
        # Solvency: pay down to zero, count arrears months — a month that
        # could not pay its men (household or retinue) stands in arrears.
        projected = _ptop_gold + gold_delta[_ptop_tid]
        if projected < 0:
            gold_delta[_ptop_tid] -= projected  # clamp to zero
        _p_seen_tops.add(_ptop_tid)
        if t["id"] == _ptop_tid:
            _p_top_lines[_ptop_tid] = lines
        if projected < 0 or any(s in fsw.ARREARS_STEPS for s in short):
            _p_arrears_hit.add(_ptop_tid)
            lines.append({"label": "The coffers could not meet the month "
                                   "(wages stand in arrears)", "amount": 0})
        _owed_n = sum(1 for _c, _r in (state.get("wage_arrears") or {}).items()
                      if isinstance(_r, dict) and _r.get("by") == t.get("holder")
                      and int(_r.get("owed") or 0) > 0) if t.get("_is_top") else 0
        if _owed_n:
            lines.append({"label": f"Back wages still owed to {_owed_n} of the household",
                          "amount": 0})
        m_out_flags = ((outs.get("finance_military") or {}).get("flags") or {})
        facts = list(m_out_flags.get("facts") or [])
        state.setdefault("facts", {})[t["id"]] = facts
        if m_out_flags.get("audit_note"):
            lines.append({"label": str(m_out_flags["audit_note"]), "amount": 0})
        if unrest.get(t["id"], 0) >= fm.UNREST_GRUMBLE_AT:
            lines.append({"label": "The reeves speak of grumbling at the wells",
                          "amount": 0})
        net = sum(int(l["amount"]) for l in lines)
        led_id = f"led|{t['id']}|{d_ord}|month"
        ledger_creates.append(("ledger", led_id, t["id"], d_ord, net, lines))
        # The steward's letter (wall-clock guarded; outside equivalence).
        if today_ord - d_ord <= fm.STEWARD_LETTER_MAX_AGE_D:
            snap = (state.get("steward") or {}).get(t["id"]) or {}
            if snap.get("cid") and snap["cid"] != t.get("holder"):
                letter_groups.setdefault((snap["cid"], t["holder"]), []).append((t, lines))
        # No toast (2026-09-23): the steward's letter above carries it.

    for _arr_top in sorted(_p_seen_tops):
        if _arr_top in _p_arrears_hit:
            arrears[_arr_top] = int(arrears.get(_arr_top, 0)) + 1
        elif arrears.get(_arr_top):
            arrears[_arr_top] = 0
            if _arr_top in _p_top_lines:
                _p_top_lines[_arr_top].append({"label": "Back wages made good", "amount": 0})

    if letter_groups:
        from db import account_cover
        title_label = fm.account_title(d)
        for (steward_cid, holder_cid), grp in sorted(letter_groups.items()):
            grp.sort(key=lambda item: (-_TIER_ORDER.get(item[0].get("tier"), 0), item[0]["id"]))
            if len(grp) == 1:
                t0, glines = grp[0]
                house, combined = t0["name"], glines
            else:
                house = (f"{grp[0][0]['name']} (+{len(grp) - 1} other titles)"
                         if len(grp) > 3 else ", ".join(t0["name"] for t0, _ in grp))
                combined = []
                for t0, glines in grp:
                    t_net = sum(int(l["amount"]) for l in glines)
                    combined.append({"label": f"— {t0['name']} —", "amount": 0})
                    combined.extend(glines)
                    combined.append({"label": f"Subtotal ({t0['name']}): "
                                     f"{'-' if t_net < 0 else ''}{fm.fmt_lsd(abs(t_net))}",
                                     "amount": 0})
            letters.append((steward_cid, holder_cid,
                            _letter_body(title_label, house, combined, d),
                            account_cover.form_of(title_label, house, combined, d, fm.MONTH_NAMES)))

    # 4) Commit the month as one transaction (cursor rides along so a crash
    #    replays the whole month cleanly). LedgerNode CREATEs go FIRST: if
    #    the engine ever falls back to non-transactional apply, the month
    #    gate's existence check above catches a mid-batch crash before any
    #    gold double-applies.
    stmts = []
    for entry in ledger_creates:
        if entry[0] == "larder":
            continue
        _kind, led_id, tid, day, net, lines = entry
        stmts.append(("CREATE (l:LedgerNode {id: $id, title_id: $t, "
                      "day: $d, kind: 'month', net: $n, lines: $l})",
                      {"id": led_id, "t": tid, "d": int(day),
                       "n": int(net), "l": json.dumps(lines)}))
    # (An NPC lord's steward's skim is charged in step 1b', before the household is paid.)
    # Wages owed to a soul long gone from a lord's pay are forgotten BEFORE the ladder reads the
    # arrears (review-fix H2: npc_debt's distress is exactly what he owes his men).
    _wp.prune(state, wbook, mkey_w)
    # The NPC solvency clamp (Realm Statecraft wave 3, Argon F11): AFTER the
    # skim, no NPC title ends the month below nothing - the AI's own starts
    # are undone first. Its county blob writes go LAST, so the dedupe below
    # keeps the write that carries every module's change.
    #   Macro-economy M1/M2: the clamp no longer forgives. Each NPC ruler's
    #   purse is pooled on his top title; since review-fix H2 his household is
    #   paid only what the pool holds (step 2), so a shortfall is wages owed to
    #   his men, and db/npc_debt.py reads his distress off those arrears;
    #   `res["npc"]` carries the month's figures. This runs even with the AI
    #   switched off (the purse law and the ladder are the engine's, not the AI's).
    try:
        from db import ruler_ai
        _res = ai_res if ai_res is not None else {"starts": [], "descriptors": [],
                                                  "blobs": set()}
        _counties_of = {}
        for _t in title_list:
            if _t.get("holder") and not _t["is_player"] and _t["tier"] == "Count":
                _counties_of.setdefault(_top_of[_t["holder"]]["id"], []).append(_t["id"])
        _tops = {h: x for h, x in _top_of.items()
                 if not (titles.get(x["id"]) or {}).get("is_player")}
        _res["npc"] = {
            "day_ord": d_ord, "mkey": _month_key(d),
            "income_of": {x["id"]: income_of.get(h, 0) for h, x in _tops.items()},
            "coin_of": {x["id"]: coin_of.get(h, 0) for h, x in _tops.items()},
            "cust_of": {x["id"]: int(x.get("_cust") or 0) for x in _tops.values()},
            "hh_of": {x["id"]: int(x.get("_wages") or 0) + int(x.get("_lights") or 0)
                      for x in _tops.values()},
            "counties_of": _counties_of,
            # review-fix H2: the month's wages the chest could not pay (the arrears the ladder reads
            # sit in state["wage_arrears"], by holder)
            "short_of": {x["id"]: int(x.get("_wshort") or 0) for x in _tops.values()},
            "holder_of": {x["id"]: h for h, x in _tops.items()},
        }
        ruler_ai.solvency(titles, gold_delta, state, _res)
        if ai_res is not None:
            module_stmts.extend(ruler_ai.blob_stmts(county_blobs, ai_res))
            # review-fix H1: what the NPC lords paid for works, materials and upkeep reaches the
            # folk who did the work (after solvency, which may undo a start and take its credit back)
            for _fc, _fn in sorted((ai_res.get("folk_credit") or {}).items()):
                _folk_add(folk_credit, _fc, _fn)
    except Exception as exc:
        print(f"[finance] ruler AI clamp skipped: {exc}")
    # The counties the steward surveyed this month (v2.19 P3): their blobs carry the new multiplier. Written
    # LAST, after every module's and the AI's snapshot, so the month's dedupe (the last write per county
    # wins) keeps one blob holding every change.
    for _sc in sorted(surveyed):
        _sb = county_blobs.get(_sc)
        if isinstance(_sb, dict):
            module_stmts.append(("MATCH (l:LocationNode {id: $id}) SET l.blob = $b",
                                 {"id": _sc, "b": json.dumps(_sb)}))
    gold_rows = [{"id": tid, "d": int(delta)}
                 for tid, delta in sorted(gold_delta.items()) if delta]
    if gold_rows:
        stmts.append(("UNWIND $rows AS r MATCH (t:TitleNode {id: r.id}) "
                      "SET t.gold = coalesce(t.gold, 0) + r.d",
                      {"rows": gold_rows}))
    # The month's wages reach the souls: ONE batched write for every named earner's purse
    # (scarcity v2.15 A, H); what the servants send home reaches their villages' folk_d.
    _wp.finish(state, wout, mkey_w, next((h for h, p_ in wbook.items() if p_["is_player"]), None))
    stmts.extend(_wp.credit_stmts(wout))
    _pt.finish(state, pout, mkey_w, next((h for h, p_ in pbook["plans"].items() if p_["is_player"]), None))
    stmts.extend(_pt.credit_stmts(pout))
    _pt.LAST_MONTH.clear()
    _pt.LAST_MONTH.update({"mkey": mkey_w, "houses": len(pbook["plans"]), "paid_d": sum(pout["spent"].values()),
                           "ms": round(pout["ms"], 1)})
    for _fc, _fn in wout["folk"].items():
        _folk_add(folk_credit, _fc, _fn)
    # THE SOULS' OWN WANTS AND GOALS (scarcity v2.14 #4, v2.15 I; db/soul_spend.py): after the wages and
    # the portions, every soul with a purse buys his cloth and his drink at the market where he lives,
    # pays his tailor and his alms, gives to a lover or a friend and saves toward one goal. The plan is
    # whole before anything changes; its one batched write (purses, market titles, stress) rides this
    # month's commit, the stores are taken from once, and the pilgrims' coin leaves after it.
    from db import soul_spend as _ss
    sout = _ss.new_out()
    _ss0 = _time.perf_counter()
    try:
        _inc = dict(wout["credits"])
        for _c, _n in pout["credits"].items():
            _inc[_c] = _inc.get(_c, 0) + int(_n)
        for _c, _n in informer_credits.items():
            _inc[_c] = _inc.get(_c, 0) + int(_n)
        _cty_title = {dem["county"]: _top_tid(tid_) for tid_, dem in sorted(demesne.items()) if dem.get("county")}
        _cty_lord = {c_: (titles.get(tid_) or {}).get("holder") for c_, tid_ in _cty_title.items()
                     if (titles.get(tid_) or {}).get("holder")}
        _castellans = {c_["castellan"] for lst_ in cs_plan["castles"].values() for c_ in lst_
                       if c_.get("castellan")}
        # A principal lent THIS month (a merchant's or a moneylender's, queued as a purse debit in
        # module_stmts and not yet written) is already out of the lender's purse: the souls' wants read it
        # net, or he would spend the same coin on his display and his feast (review F1, v2.19 blocker).
        _lent = {}
        for _ln in ((ai_res or {}).get("loans") or []):
            _lp = int(((_ln.get("params") or {}).get("p")) or 0)       # an undone loan's statement is zeroed
            if _lp > 0 and _ln.get("lender"):
                _lent[_ln["lender"]] = _lent.get(_ln["lender"], 0) - _lp
        sout = _ss.settle(conn, state, econ, d, mkey_w, d_ord, _inc, _cty_title, _cty_lord,
                          {t_["holder"] for t_ in title_list if t_["holder"]},
                          player_titles={t_["id"] for t_ in title_list if t_["is_player"]},
                          castellans=_castellans, purse_delta=_lent)
        _ss_stmts = _ss.credit_stmts(sout, d_ord)      # built first: nothing is changed if it fails
        _ss.commit_plan(state, econ, sout)
        stmts.extend(_ss_stmts)
        for _fc, _fn in sout["folk"].items():
            _folk_add(folk_credit, _fc, _fn)
        _ss.LAST_MONTH["month_ms"] = round((_time.perf_counter() - _ss0) * 1000.0, 1)
    except Exception as exc:
        sout = _ss.new_out()
        print(f"[finance] the souls' wants skipped (nobody spends this month): {exc}")
    for entry in ledger_creates:
        if entry[0] == "larder":
            stmts.append(("MATCH (l:LocationNode {id: $id}) SET l.larder = $v",
                          {"id": entry[1], "v": int(entry[2])}))
    # The modules' statements (a steward's purse credit, a county blob with a
    # decayed work, a creditor's render, a loan's balance) — one write per
    # county blob: the shared dict means the LAST write carries every change.
    seen_blob = set()
    for q, p in reversed(module_stmts):
        if "SET l.blob" in q:
            key = (p or {}).get("id")
            if key in seen_blob:
                continue
            seen_blob.add(key)
        stmts.append((q, p))
    # Prune old player accounts (deterministic by age).
    horizon = d_ord - fm.LEDGER_KEEP_ACCOUNTS * 31
    # (a ledger line a CASE cites, or an undoomed crime's trail records, is evidence and is kept:
    # cases C2a / C3, purse.cited_ledger_ids — a month account included, the skim's short render)
    from db import purse as _purse
    # (never bind an EMPTY list to `IN $keep` inside the atomic batch: an untyped [] may fail the
    # binder and roll back the whole month. Two statements, with and without the clause.)
    _keep = list(_purse.cited_ledger_ids(conn) or [])
    if _keep:
        stmts.append(("MATCH (l:LedgerNode {kind: 'month'}) WHERE l.day < $h "
                      "AND NOT l.id IN $keep DELETE l", {"h": horizon, "keep": _keep}))
    else:
        stmts.append(("MATCH (l:LedgerNode {kind: 'month'}) WHERE l.day < $h "
                      "DELETE l", {"h": horizon}))
    # ... and the purse's rows on the same horizon (review M4: 27k NPC rows after five years, never read)
    if _keep:
        stmts.append(("MATCH (l:LedgerNode {kind: 'purse'}) WHERE l.day < $h "
                      "AND NOT l.id IN $keep DELETE l", {"h": horizon, "keep": _keep}))
    else:
        stmts.append(("MATCH (l:LedgerNode {kind: 'purse'}) WHERE l.day < $h DELETE l",
                      {"h": horizon}))
    state["day"] = d_ord
    # (the finance state blob is NOT written inside this transaction: a rolled-back >1.5 KB string
    #  update wedges the row. It is saved after the COMMIT - by daily_pass at the month boundary.)
    _atomic(conn, stmts)
    try:
        from db import statecraft_books as _sb_m
        for _t in title_list:
            if _t.get("is_player"):
                _sb_m.record_known_delta(conn, _t["id"], int(gold_delta.get(_t["id"], 0)), day_ord=d_ord)
    except Exception as exc:
        print(f"[finance] statecraft book delta skipped: {exc}")
    # An heir's unpaid relief is paid in instalments, TITLE -> TITLE, as far as the payer's chest holds
    # (M2, R8): after the commit, so the chest read is this month's; keyed per payer and month so a replayed
    # month pays nothing twice. The unpaid balance stays in state["relief_due"] until it is settled.
    _pay_relief_instalments(conn, state, titles, mkey_r, d_ord)
    _feudal_monthly_duties(conn, state, econ, d, d_ord)
    _save_state(conn, state)
    _bump_opinions_batch(conn, wout["opinion"])       # a man owed his wages thinks the less of his lord
    _pt.apply_after_commit(conn, pout, d)     # a kinsman paid short thinks the less of his head (one batched write)
    _cs.apply_after_commit(conn, cs_plan)     # a castellan to his castle, a servant let go, a guest sent home
    _ss.apply_after_commit(conn, sout, d)     # the pilgrims' coin leaves, the small regards move, the goals reached are remembered
    # The commons' render leaves their purse (review-fix B1): the titles' credits are committed, so
    # the debit lands now, in the same econ state and the same save as the month's credits below.
    # Stamped per county: a second application of the same month's render debits nothing.
    for _fc, _fn in sorted(folk_taken.items()):
        _fr = (econ.get("counties") or {}).get(_fc)
        if isinstance(_fr, dict) and _fn > 0 and _fr.get("render_mk") != mkey_r:
            _fr["folk_d"] = max(0, int(_fr.get("folk_d") or 0) - int(_fn))
            _fr["render_mk"] = mkey_r
            _fr["render_paid_d"] = max(0, int(_fn) - int(tallage_paid.get(_fc, 0)))   # (the render's own: a tallage rode _fn too)
    for _fc, _fn in sorted(extra_folk_taken.items()):
        _fr = (econ.get("counties") or {}).get(_fc)
        if isinstance(_fr, dict) and _fn > 0 and _fr.get("comm_skim_mk") != mkey_r:
            _fr["folk_d"] = max(0, int(_fr.get("folk_d") or 0) - int(_fn))
            _fr["comm_skim_mk"] = mkey_r
    # The month's purchases from local folk reach their purses (scarcity v2.15 B): the titles'
    # debits are committed, so the credits land now, in the econ state saved just below.
    for _fc, _fn in sorted(folk_credit.items()):
        _fr = (econ.get("counties") or {}).get(_fc)
        if isinstance(_fr, dict) and _fn > 0:
            _fr["folk_d"] = int(_fr.get("folk_d") or 0) + int(_fn)
    # The folk's inflow ring (v2.19 P3, the survey's record): at each month end the coin that came into a
    # county's folk_d this month (purse._write's `folk_in_acc`, plus the credits just applied above)
    # becomes the newest of the last SURVEY_RING months in c["folk_in_12m"]. Stamped, so a replay rolls once.
    for _fc, _fr in sorted((econ.get("counties") or {}).items()):
        if isinstance(_fr, dict) and _fr.get("folk_in_mk") != mkey_r:
            _in = int(_fr.get("folk_in_acc") or 0) + max(0, int(folk_credit.get(_fc, 0)))
            _fr["folk_in_12m"] = (list(_fr.get("folk_in_12m") or ()) + [_in])[-_fpol.SURVEY_RING:]
            _fr["folk_in_acc"] = 0
            _fr["folk_in_mk"] = mkey_r
    _ss.apply_econ(econ, sout)                 # the parish's share of the souls' alms (the folk's rode folk_credit)
    for _cc, _cn in sorted(church_credit.items()):
        _cr = (econ.get("counties") or {}).get(_cc)     # an abbey loan repaid to its parish chest (comb f1)
        if isinstance(_cr, dict) and _cn > 0:
            _cr["church_d"] = int(_cr.get("church_d") or 0) + int(_cn)
    _econ.save(conn, econ)

    # 4a2) The misers' lump sums that write through the graph (v2.19 P3, soul_spend.apply_outlets): a feast
    #      held in the econ and finance state this pass holds, a manor asked of his lord. Both states are saved
    #      again here; a month already struck planned nothing (state["soul_spend_month"]).
    if sout.get("outlets"):
        try:
            _ss.apply_outlets(conn, sout, d, econ, state)
            _econ.save(conn, econ)
            _save_state(conn, state)
        except Exception as exc:
            print(f"[finance] the misers' outlets skipped: {exc}")

    # 4b) The consumers (finances II): the skim's deed, the promotes, the
    #     officers' nudges and asks — after the commit, never inside it.
    try:
        fsw.after_commit(conn, _this_module(), state, mods, title_list, d, d_ord, today_ord,
                         econ=econ)
        _fa_ac = fsw._mod("finance_audit")
        if _fa_ac and (comm_skims or marshal_skims_paid):
            for _t_sk, _sk_fl, _sk_fid, _sk_cty in comm_skims + marshal_skims_paid:
                try:
                    _fa_ac.record_skim_deed(conn, state, _t_sk["id"], _sk_fl, d_ord,
                                            _t_sk.get("holder") or "", _sk_fid, _sk_cty,
                                            is_player=bool(_t_sk.get("is_player")))
                except Exception as exc:
                    print(f"[finance] extra skim deed skipped ({_t_sk['id']}): {exc}")
        # The render ride's deeds and the steward's word of them (db/render_ride.py): the month
        # is committed, so the deeds can exist and be told.
        for _t in title_list:
            _r = render_of.get(_t["id"]) or {}
            if _r.get("ride"):
                try:
                    from db import render_ride as _rr_ac
                    _rr_ac.after_commit(conn, state, _t, _r,
                                        county_blobs.get(_r.get("county")) or {}, d_ord, fm)
                except Exception as exc:
                    print(f"[finance] render ride consumers skipped ({_t['id']}): {exc}")
        # Render day reads the ride once a clock day (db/render_day.py): the month has just
        # been struck, perhaps after that day's first tick, so its memo is asked again.
        try:
            from db import render_day as _rd_month
            _rd_month.reset_memo()
        except Exception:
            pass
        _save_state(conn, state)
        try:
            from db import statecraft_books as _sb_r
            for _t in title_list:
                if _t.get("is_player") and _t["id"] == _top_tid(_t["id"]):
                    _sb_r.monthly_chest_reconcile(conn, _t["id"], d_ord, finance_state=state)
        except Exception as exc:
            print(f"[finance] monthly chest reconcile skipped: {exc}")
    except Exception as exc:
        print(f"[finance] after-commit consumers skipped: {exc}")

    # 4c) The ruler AI's descriptors: arms shares through manpower's own
    #     state; council swaps through council_engine's doors with THIS
    #     state (the daily pass holds and saves it - a door that saved its
    #     own copy would be clobbered).
    if ai_res is not None and (ai_res.get("descriptors") or ai_res.get("loans")):
        try:
            from db import ruler_ai
            ruler_ai.after_commit(conn, state, ai_res, d, econ=econ)
            _save_state(conn, state)
        except Exception as exc:
            print(f"[finance] ruler AI after-commit skipped: {exc}")

    # 4c2) Poverty politics (macro-economy M6, db/risings.py): NPC rulers'
    #      pressure, claims from poverty and risings - after the commit, with
    #      the simulated day passed explicitly; month-stamped in `state`
    #      (a replayed month changes nothing). Independent of the AI's
    #      descriptors (the step must run every month), so it is its own call.
    try:
        from db import risings
        risings.month_step(conn, state, d, d_ord, econ=econ)
        _save_state(conn, state)
    except Exception as exc:
        print(f"[finance] risings skipped: {exc}")

    # 4c2b) War ambition sensing & road rumours (war-ambition P3, db/war_sensing.py):
    #       post-commit, month-stamped in `state`, writes NPC `threat_until`.
    try:
        from db import war_sensing
        war_sensing.month_pass(conn, state, econ, d_ord)
        _save_state(conn, state)
    except Exception as exc:
        print(f"[finance] war sensing skipped: {exc}")

    # 4c3) Burglary (scarcity v2.19 item 8, db/burglary.py): the rich souls' hoards draw thieves -
    #      a keyed monthly pass, CHAR purse to CHAR purse, post-commit, month-stamped in `state`
    #      (a replayed month changes nothing).
    try:
        from db import burglary, strongbox
        strongbox.deposit_all(conn)         # the month's savings are in the boxes a thief may find
        burglary.month_pass(conn, state, econ, d, d_ord)
        _save_state(conn, state)
    except Exception as exc:
        print(f"[finance] burglary skipped: {exc}")

    # 4d) Commodities waves 2-5, post-commit: the AI's queued dearth deeds are
    #     recorded, wrecks left 30 days lapse to the shore folk, and a lord
    #     sitting on a full barn while his county starves is found out
    #     (hoard_in_dearth, once per 180 days per lord - replay-safe by its
    #     deed_marks). Deeds are their own writes; econ and state are saved
    #     again here, outside any transaction.
    try:
        from db import econ_edicts
        econ_edicts.month_check(conn, econ, state, d)
        _econ.save(conn, econ)
        _save_state(conn, state)
    except Exception as exc:
        print(f"[finance] econ month check skipped: {exc}")

    # 5) Letters mint post-commit (the post engine keeps its own ledger).
    # The account is a FORM (blob `form`, drawn as a document); the steward's
    # own note above it is model-written later or not at all
    # (db/account_cover.py). Until it lands the body is the form in words,
    # so every older reader still has a whole letter.
    for steward_cid, holder_cid, body, form in letters:
        try:
            from db import post_engine
            lid = post_engine.create_letter(conn, steward_cid, holder_cid,
                                            body, intent="news",
                                            origin="instrument")
            letter = post_engine.load_letter(conn, lid) if lid else None
            if letter is not None:
                letter["form"] = form
                letter["body_is_form"] = True
                post_engine.save_letter(conn, letter)
                from db import account_cover
                account_cover.queue(conn, lid, steward_cid, holder_cid, form)
        except Exception as exc:
            print(f"[finance] steward letter skipped: {exc}")


def _harvest_word(harvest):
    if harvest >= 1.15:
        return "a fat harvest"
    if harvest >= 1.0:
        return "a fair harvest"
    if harvest >= 0.85:
        return "a thin harvest"
    return "a hungry harvest"


def _letter_body(title_label, house_name, lines, d):
    # The clerk's schedule, in the clerk's words (a FORM, not anyone's voice):
    # the steward's own note above it is model-written (db/account_cover.py).
    h = house_name["name"] if isinstance(house_name, dict) else str(house_name)
    parts = [f"The account of {title_label} of {h}, "
             f"set down this {d.day} day of {fm.MONTH_NAMES[d.month - 1]}."]
    for l in lines:
        amt = int(l["amount"])
        if amt:
            sign = "received" if amt > 0 else "paid out"
            parts.append(f"{l['label']}: {fm.fmt_lsd(abs(amt))} {sign}.")
        else:
            parts.append(f"{l['label']}.")
    return " ".join(parts)[:900]


# ---------------------------------------------------------------------------
# The King's Geld (M3) — the scaling sink with a face
# ---------------------------------------------------------------------------

def _player_top_and_liege(conn):
    """(player_cid, player_top_title, liege_top_title, liege_holder_cid).
    liege fields are None when the player answers to no one."""
    # The realm top is read through db/lieges (de facto, independence honoured,
    # a LIVING holder): the old walk ignored independent_since and took any
    # holder row, so a dead king still issued the geld and the charters. An
    # empty crown seat gives liege_holder None with liege_top still set: the
    # geld stands assessed to the crown but no letter comes, and a licence is
    # granted unasked (nobody to refuse it).
    from db import lieges as lg
    pid = lg.player_id(conn)
    if not pid:
        return None, None, None, None
    held = [r[0] for r in _rows(conn, "MATCH (p:Character {id: $p})"
                                      "-[:HOLDS_TITLE]->(t:TitleNode) "
                                      "RETURN t.id ORDER BY t.id", {"p": pid})]
    if not held:
        return pid, None, None, None
    tiers = {r[0]: r[1] for r in _rows(
        conn, "MATCH (t:TitleNode) RETURN t.id, t.tier")}
    # Same choice as before (highest tier among held, first by id on a tie);
    # lg.top_title would break ties by anchor/home, a different pick.
    top_held = max(held, key=lambda t: _TIER_ORDER.get(tiers.get(t), 0))
    cur = lg.realm_top_title(conn, top_held)
    if not cur or cur in held:
        return pid, top_held, None, None
    return pid, top_held, cur, lg.holder_of(conn, cur)


def _geld_assessment(conn, state):
    """What the crown asks of the player: ~GELD_MULT months of base coin
    render across held county titles (durable math, no live reads)."""
    titles, lieges, demesne = _bulk_world(conn)
    total = 0
    from db import finance_sweep as fsw
    for tid, t in sorted(titles.items()):
        if not t["is_player"] or t["tier"] != "Count" or tid not in demesne:
            continue
        # A gaged county's render is the creditor's, not the lord's: the
        # crown does not assess it while the gage stands (finances II).
        if fsw.gage_of(state, demesne[tid].get("county") or ""):
            continue
        snap = (state.get("steward") or {}).get(tid) or {"stw": 8}
        _tot, coin, _k, _h = _render_month(
            tid, demesne[tid], 1066, 6, "customary", snap.get("stw", 8))
        total += coin
    return max(60, int(round(total * fm.GELD_MULT)))


def _geld_due(g, d, d_ord):
    """Is a demand due this day? Pure per (anchor, calendar) — replay-safe."""
    anchor = int(g.get("anchor") or d_ord)
    first = anchor + fm.GELD_FIRST_MIN_D + int(
        h01(f"geld|first|{anchor}") * fm.GELD_FIRST_SPAN_D)
    if d_ord == first and not (g.get("fired") or {}).get("first"):
        return "first"
    if d_ord <= first:
        return None
    # Yearly: one demand in spring, sometimes another after Michaelmas.
    y = d.year
    k1 = datetime.date(y, 3, 25).toordinal() + int(h01(f"geld|{y}|1") * 60)
    if d_ord == k1 and not (g.get("fired") or {}).get(f"{y}|1"):
        return f"{y}|1"
    if h01(f"geld|{y}|2") < fm.GELD_PER_YEAR_P2:
        k2 = datetime.date(y, 9, 29).toordinal() + int(h01(f"geld|{y}|2s") * 45)
        if d_ord == k2 and not (g.get("fired") or {}).get(f"{y}|2"):
            return f"{y}|2"
    return None


def _geld_answer_riding(conn):
    """The lord's word on the geld rides in a letter to his steward
    (db/matter_post.py): the reeve does not collect at the default under it."""
    try:
        from db import matter_post
        return matter_post.kind_riding(conn, "geld")
    except Exception as exc:
        print(f"[finance] riding geld answer unread: {exc}")
        return False


def _geld_day(conn, d, d_ord, today_ord, events, state):
    """The geld's daily gate: fire due demands, auto-collect the overdue."""
    g = state.setdefault("geld", {})
    if "anchor" not in g:
        g["anchor"] = d_ord
    pending = g.get("pending")
    if pending and d_ord - int(pending["day"]) >= fm.GELD_AUTO_DAYS \
            and not _geld_answer_riding(conn):
        _geld_apply(conn, state, "auto", d_ord, events)
        pending = g.get("pending")
    if pending:
        return
    key = _geld_due(g, d, d_ord)
    if not key:
        return
    pid, top_held, liege_top, liege_holder = _player_top_and_liege(conn)
    g.setdefault("fired", {})[key] = True
    if not pid or not top_held or not liege_top:
        return  # the player IS the crown — they call gelds, none call on them
    amount = _geld_assessment(conn, state)
    g["pending"] = {"day": d_ord, "amount": amount, "title": top_held,
                    "liege_title": liege_top, "liege": liege_holder or ""}
    # No toast (2026-09-23): the king's writ below is the word of it.
    if liege_holder and today_ord - d_ord <= fm.STEWARD_LETTER_MAX_AGE_D:
        try:
            from db import instrument_cover
            # The writ is the clerk's sealed schedule (narration); the
            # king's own words are the model-written cover beneath it.
            body = (f"Under the king's seal: a geld of {fm.fmt_lsd(amount)} is "
                    "assessed upon the lord's lands, to be rendered to the "
                    "crown. The reeve will come for it within the month.")
            _writ = instrument_cover.mint_sealed(conn, "geld_writ", liege_holder,
                                                 pid, body, intent="summons")
            if _writ:
                # the writ IS the word of it: the geld's docket card is held
                # until he opens it (db/bearer.py)
                from db import bearer
                bearer.claim(conn, "geld", _writ)
        except Exception as exc:
            print(f"[finance] geld letter skipped: {exc}")


def _geld_apply(conn, state, choice, d_ord, events, plead_roll=None):
    """Settle the pending demand. Returns a result dict for the API."""
    g = state.setdefault("geld", {})
    pending = g.get("pending")
    if not pending:
        return {"ok": False, "reason": "no geld stands assessed"}
    amount = int(pending["amount"])
    pid, _th, _lt, _lh = _player_top_and_liege(conn)
    title = (top_title_id(conn, pid, is_player=True) if pid else "") or pending["title"]
    liege_title = pending.get("liege_title")
    liege = pending.get("liege")
    trow = _one(conn, "MATCH (t:TitleNode {id: $t}) RETURN coalesce(t.gold, 0)",
                {"t": title})
    treasury = int(trow[0]) if trow else 0
    lines = []
    note = ""
    moved = 0       # pence purse.transfer moved: its own ledger line is the geld's record (R13)

    if choice == "plead":
        if pending.get("pled"):
            return {"ok": False, "reason": "the reeve has heard the pleading once"}
        pending["pled"] = True
        stw = 8
        if pid:
            stw = stewardship_of(conn, pid)
        roll = (plead_roll if plead_roll is not None
                else int(h01(f"geldplead|{title}|{pending['day']}") * 100) + 1)
        if roll + stw >= fm.GELD_PLEAD_DC:
            amount = amount // 2
            pending["amount"] = amount
            _save_state(conn, state)
            note = "The reeve squints at the books and halves the assessment."
            return {"ok": True, "pled": True, "halved": True, "amount": amount,
                    "note": note}
        if liege and pid:
            _bump_opinion(conn, liege, pid, fm.GELD_PLEAD_FAIL_OPINION)
        _save_state(conn, state)
        note = "The reeve is unmoved; the full sum stands."
        return {"ok": True, "pled": True, "halved": False, "amount": amount,
                "note": note}

    if choice == "refuse":
        g["refused"] = {"day": d_ord, "amount": amount}
        g["pending"] = None
        if liege and pid:
            _bump_opinion(conn, liege, pid, fm.GELD_REFUSE_OPINION)
        lines.append({"label": "The king's geld — REFUSED", "amount": 0})
        note = "The rider leaves empty-handed. Kings remember."
    elif choice == "squeeze":
        if treasury < amount:
            check_chest_spend(conn, title, amount, day_ord=d_ord)
        pay = min(amount, treasury)
        if pid:
            for tid in [r[0] for r in _rows(
                    conn, "MATCH (p:Character {id: $p})-[:HOLDS_TITLE]->"
                          "(t:TitleNode {tier: 'Count'}) RETURN t.id",
                    {"p": pid})]:
                state.setdefault("squeeze", {})[tid] = True
        moved = _pay_geld(conn, title, liege_title, pay)
        g["pending"] = None
        lines.append({"label": "The king's geld — paid by squeezing the "
                               "hundreds", "amount": -pay})
        note = ("The reeves go out twice this season. The wells will talk."
                if pay >= amount else
                "Even squeezed, the coffers came short; the rest is owed in name.")
    else:  # pay | auto
        if treasury < amount:
            check_chest_spend(conn, title, amount, day_ord=d_ord)
        pay = min(amount, treasury)
        moved = _pay_geld(conn, title, liege_title, pay)
        g["pending"] = None
        label = ("The king's geld — collected by the reeve"
                 if choice == "auto" else "The king's geld — paid")
        lines.append({"label": label, "amount": -pay})
        note = ("Paid in full." if pay >= amount
                else "The coffers came short; the shortfall is noted at court.")
        if pay < amount and liege and pid:
            _bump_opinion(conn, liege, pid, fm.GELD_PLEAD_FAIL_OPINION)

    led_id = f"led|{title}|{d_ord}|geld"
    if moved <= 0 and not _one(conn, "MATCH (l:LedgerNode {id: $id}) RETURN l.id",
                {"id": led_id}):
        net = sum(int(l["amount"]) for l in lines)
        conn.execute("CREATE (l:LedgerNode {id: $id, title_id: $t, day: $d, "
                     "kind: 'geld', net: $n, lines: $ls})",
                     {"id": led_id, "t": title, "d": d_ord, "n": net,
                      "ls": json.dumps(lines)})
    _save_state(conn, state)
    # No toast (2026-09-23): the ledger keeps it, and the result (with its
    # note) goes back to whoever settled it.
    return {"ok": True, "choice": choice, "note": note}


def _pay_geld(conn, from_title, liege_title, pay):
    """The geld leaves the vassal's chest and reaches the liege's (purse.transfer: a real payer and payee,
    the ledger line written by the transfer). Returns the pence that moved (R13/B1)."""
    if pay <= 0:
        return 0
    from db import purse as _purse_geld
    return int(_purse_geld.transfer(
        conn, ("title", from_title), ("title", liege_title) if liege_title else None,
        int(pay), "the king's geld", partial=True) or 0)


def geld_respond(conn, choice):
    """API entry: answer the standing demand (pay/plead/squeeze/refuse)."""
    state = _load_state(conn)
    d = _one(conn, "MATCH (g:GameState) RETURN g.current_date")
    today = d[0] if d and d[0] else datetime.date(1066, 1, 1)
    if hasattr(today, "date"):
        today = today.date()
    return _geld_apply(conn, state, choice, today.toordinal(), None)


def geld_call(conn):
    """The player-as-crown levies a geld on every vassal county — once a
    year, and the counties remember it."""
    state = _load_state(conn)
    pid, top_held, liege_top, _lh = _player_top_and_liege(conn)
    if not pid or not top_held:
        return {"ok": False, "reason": "you hold no seal"}
    if liege_top:
        return {"ok": False, "reason": "only the crown calls a geld"}
    d = _one(conn, "MATCH (g:GameState) RETURN g.current_date")
    today = d[0] if d and d[0] else datetime.date(1066, 1, 1)
    if hasattr(today, "date"):
        today = today.date()
    g = state.setdefault("geld", {})
    if g.get("called_year") == today.year:
        return {"ok": False, "reason": "one geld a year is tyranny enough"}
    titles, lieges, demesne = _bulk_world(conn)
    taken = 0
    counties = 0
    unrest = state.setdefault("unrest", {})
    for tid, t in sorted(titles.items()):
        if t["tier"] != "Count" or t["is_player"] or tid not in demesne:
            continue
        # every county whose chain tops out at the player pays
        cur, hops = tid, 0
        while lieges.get(cur) and hops < 6:
            cur = lieges[cur]
            hops += 1
        if cur != top_held:
            continue
        snap = {"stw": 8}
        _tot, coin, _k, _h = _render_month(tid, demesne[tid], 1066, 6,
                                           "customary", 8)
        ask = int(round(coin * fm.GELD_MULT))
        payer_tid = (top_title_id(conn, t["holder"], is_player=False) if t.get("holder") else "") or tid
        row = _one(conn, "MATCH (t:TitleNode {id: $t}) RETURN "
                         "coalesce(t.gold, 0)", {"t": payer_tid})
        pay = min(ask, int(row[0]) if row else 0)
        if pay > 0:
            taken += _pay_geld(conn, payer_tid, top_held, pay)
        unrest[tid] = min(100, unrest.get(tid, 0) + fm.GELD_CALL_UNREST)
        counties += 1
    g["called_year"] = today.year
    d_ord = today.toordinal()
    led_id = f"led|{top_held}|{d_ord}|geld"
    if not _one(conn, "MATCH (l:LedgerNode {id: $id}) RETURN l.id",
                {"id": led_id}):
        conn.execute("CREATE (l:LedgerNode {id: $id, title_id: $t, day: $d, "
                     "kind: 'geld', net: $n, lines: $ls})",
                     {"id": led_id, "t": top_held, "d": d_ord, "n": taken,
                      "ls": json.dumps([{"label": f"A geld called upon "
                                                  f"{counties} counties",
                                         "amount": taken}])})
    _save_state(conn, state)
    return {"ok": True, "taken_d": taken, "taken_s": fm.fmt_lsd(taken),
            "counties": counties}


def _church_ask_day(conn, d, d_ord, today_ord, events, state):
    """The fabric fund (M5): the church asks, wealth-banded, by letter —
    the ANSWER is the existing alms rail (coin -> piety at the chapel).
    First ask lands early (the slow-pace visibility rule), then yearly."""
    c = state.setdefault("church", {})
    if "anchor" not in c:
        c["anchor"] = d_ord
    anchor = int(c["anchor"])
    first = anchor + fm.CHURCH_ASK_FIRST_MIN_D + int(
        h01(f"church|first|{anchor}") * fm.CHURCH_ASK_FIRST_SPAN_D)
    key = None
    if d_ord == first and not (c.get("fired") or {}).get("first"):
        key = "first"
    elif d_ord > first:
        y = d.year
        k1 = datetime.date(y, 11, 1).toordinal() + int(
            h01(f"church|{y}") * 30)
        if d_ord == k1 and not (c.get("fired") or {}).get(str(y)):
            key = str(y)
    if not key:
        return
    c.setdefault("fired", {})[key] = True
    pid, top_held, _lt, _lh = _player_top_and_liege(conn)
    if not pid or not top_held:
        return
    trow = _one(conn, "MATCH (t:TitleNode {id: $t}) RETURN "
                      "coalesce(t.gold, 0)", {"t": top_held})
    ask = max(fm.CHURCH_ASK_MIN,
              int(round((int(trow[0]) if trow else 0)
                        * fm.CHURCH_ASK_TREASURY_FRAC)))
    # The court chaplain carries the ask; without one, the parish waits.
    seat = _seat_fort(conn, top_held)
    chaplain = None
    if seat:
        for q in ("MATCH (c:Character)-[:LOCATED_IN]->"
                  "(f:LocationNode {id: $f}) RETURN c.id, c.roles",
                  "MATCH (f:LocationNode {id: $f})-[:CONTAINS*1..4]->"
                  "(n:LocationNode)<-[:LOCATED_IN]-(c:Character) "
                  "RETURN c.id, c.roles"):
            try:
                for r in _rows(conn, q, {"f": seat}):
                    roles = {str(x).strip().lower() for x in (r[1] or [])}
                    if roles & {"chaplain", "castle chaplain",
                                "court chaplain", "priest"}:
                        chaplain = r[0]
                        break
            except Exception:
                continue
            if chaplain:
                break
    # No toast (2026-09-23): the chaplain's letter below asks it.
    if chaplain and today_ord - d_ord <= fm.STEWARD_LETTER_MAX_AGE_D:
        try:
            from db import instrument_cover
            # The fabric roll is the clerk's schedule (narration); the
            # chaplain's own plea is the model-written cover beneath it.
            body = (f"The fabric roll of the church: the roof wants lead and "
                    f"the fabric fund stands thin. A gift of {fm.fmt_lsd(ask)} "
                    "is asked of the lord, to be given as alms.")
            instrument_cover.mint_sealed(conn, "church_fabric", chaplain, pid,
                                         body, intent="request")
        except Exception as exc:
            print(f"[finance] church ask letter skipped: {exc}")


_WAGES_OWED = ("your lord owes you back wages",
               "your wages have not been paid in full; your lord owes you")
_WAGES_OWED_LONG = ("your lord has owed you your wages for some months now",
                    "you have gone short of your wages for months, and your lord still owes them")
WAGES_LONG_MONTHS = 3        # owed this many months or more reads as "for some months"


def wages_facts(conn, npc_cid, npc_room=None):
    """ONE line for a soul his lord owes back wages (finances M3; the one wage book since scarcity v2.15:
    finance_state["wage_arrears"][cid] = {by, owed, months}, wages_pay). A plain fact: no sum, no count,
    no word on how to speak of it. Zero-cost when he is paid - absence is the rule. `npc_room` is kept
    for the caller's signature; the book knows who is owed wherever he stands."""
    state = _load_state(conn)
    rec = (state.get("wage_arrears") or {}).get(npc_cid)
    if not isinstance(rec, dict) or int(rec.get("owed") or 0) <= 0 or not rec.get("by"):
        return []
    if rec.get("by") == npc_cid:
        return []
    long_ = int(rec.get("months") or 0) >= WAGES_LONG_MONTHS
    opts = _WAGES_OWED_LONG if long_ else _WAGES_OWED
    pick = opts[zlib.crc32(f"wages|{npc_cid}".encode("utf-8")) % len(opts)]
    return [f"WAGES: {pick}."]


def set_tax(conn, pid, title_id, rate):
    """Instruct the steward: the new rate binds from the NEXT account."""
    if rate not in fm.TAX_MULT:
        return {"ok": False, "reason": "no such rate"}
    row = _one(conn, "MATCH (c:Character {id: $p})-[:HOLDS_TITLE]->"
                     "(t:TitleNode {id: $t}) RETURN t.id",
               {"p": pid, "t": title_id})
    if not row:
        return {"ok": False, "reason": "that seal is not yours"}
    state = _load_state(conn)
    state.setdefault("tax_next", {})[title_id] = rate
    _save_state(conn, state)
    return {"ok": True, "rate": rate,
            "note": "The steward notes it; the new rate binds from the next account."}


# ---------------------------------------------------------------------------
# The valve — the ONLY bridge between treasury and purse
# ---------------------------------------------------------------------------

def check_chest_spend(conn, tid, cost_d, *, day_ord=None):
    """Pre-spend check: discover and reconcile any hidden chest shortfall if actual < cost <= book_d."""
    from db import statecraft_books as _sb
    return _sb.check_chest_spend(conn, tid, cost_d, day_ord=day_ord)


def treasury_move(conn, pid, title_id, op, amount, at_fort=None):
    """Draw from (or deposit to) a held title's coffers. Returns a dict
    {ok, reason?, purse, treasury, noticed?}."""
    try:
        amount = int(amount)
    except (TypeError, ValueError):
        return {"ok": False, "reason": "a sum must be named"}
    if amount <= 0:
        return {"ok": False, "reason": "a sum must be named"}
    if op not in ("draw", "deposit"):
        return {"ok": False, "reason": "unknown op"}
    held_ok = _one(conn, "MATCH (c:Character {id: $p})-[:HOLDS_TITLE]->"
                         "(t:TitleNode {id: $t}) RETURN t.id ORDER BY t.id LIMIT 1",
                   {"p": pid, "t": title_id})
    if not held_ok:
        return {"ok": False, "reason": "that seal is not yours to break"}
    # Unified Realm Treasury: any held title moves coin on the ruler's single top title.
    consolidate_for_ruler(conn, pid)
    title_id = top_title_id(conn, pid, is_player=True) or title_id
    row = _one(conn, "MATCH (c:Character {id: $p}), (t:TitleNode {id: $t}) "
                     "RETURN coalesce(c.gold, 0), coalesce(t.gold, 0)",
               {"p": pid, "t": title_id})
    if not row:
        return {"ok": False, "reason": "that seal is not yours to break"}
    from db import treasury_chest as _tc
    tr = _tc.treasury_room_for_title(conn, pid, title_id)
    if tr.get("fort_id") and not tr.get("player_here"):
        return {"ok": False, "reason": "not_at_treasury", "treasury_room": tr,
                "error": f"Go to {tr['room_name']} at {tr['fort_name']} to move coin between your purse and the treasury."}
    purse, treasury = int(row[0]), int(row[1])

    state = _load_state(conn)
    d = _one(conn, "MATCH (g:GameState) RETURN g.current_date")
    today = d[0] if d and d[0] else datetime.date(1066, 1, 1)
    if hasattr(today, "date"):
        today = today.date()
    mkey = _month_key(today)
    day_ord = today.toordinal()
    valve = state.setdefault("valve", {})
    vt = valve.setdefault(title_id, {})
    if vt.get("month") != mkey:
        vt.clear()
        vt.update({"month": mkey, "drawn": 0, "start": treasury,
                   "deposited_regard": False, "seq": 0})
    noticed = None

    if op == "draw":
        if amount > treasury:
            chk = check_chest_spend(conn, title_id, amount, day_ord=day_ord)
            if chk.get("discovered"):
                return {"ok": False, "reason": chk["error"], "error": chk["error"],
                        "shortfall_discovered": True, "shortfall_d": chk["shortfall_d"],
                        "purse": purse, "treasury": treasury}
            return {"ok": False, "reason": "the coffers do not hold it",
                    "purse": purse, "treasury": treasury}
        vt["drawn"] = int(vt.get("drawn", 0)) + amount
        soft_cap = int(vt.get("start", treasury) * fm.TREASURY_DRAW_SOFT_CAP)
        over_cap = vt["drawn"] > soft_cap > 0
        stw_cid = ((state.get("steward") or {}).get(title_id) or {}).get("cid")
        if over_cap and not vt.get("regard_hit") and stw_cid and stw_cid != pid:
            _bump_opinion(conn, stw_cid, pid, fm.STEWARD_REGARD_HIT)
            vt["regard_hit"] = True
            noticed = "The steward enters it in the roll without a word."
        label = "Drawn to my lord's privy purse"
        purse += amount
        treasury -= amount
        delta_c, delta_t = amount, -amount
    else:
        if amount > purse:
            return {"ok": False, "reason": "your purse does not hold it",
                    "purse": purse, "treasury": treasury}
        if not vt.get("deposited_regard"):
            stw_cid = ((state.get("steward") or {}).get(title_id) or {}).get("cid")
            if stw_cid and stw_cid != pid:
                _bump_opinion(conn, stw_cid, pid, fm.STEWARD_REGARD_DEPOSIT)
            vt["deposited_regard"] = True
        label = "Paid into the coffers from the privy purse"
        purse -= amount
        treasury += amount
        delta_c, delta_t = -amount, amount

    vt["seq"] = int(vt.get("seq", 0)) + 1
    led_id = f"led|{title_id}|{day_ord}|{op}|{vt['seq']}"
    lines = [{"label": label, "amount": amount if op == "draw" else -amount}]
    _atomic(conn, [
        ("MATCH (c:Character {id: $p}) SET c.gold = coalesce(c.gold, 0) + $d",
         {"p": pid, "d": delta_c}),
        ("MATCH (t:TitleNode {id: $t}) SET t.gold = coalesce(t.gold, 0) + $d",
         {"t": title_id, "d": delta_t}),
        ("CREATE (l:LedgerNode {id: $id, title_id: $t, day: $d, kind: $k, "
         "net: $n, lines: $l})",
         {"id": led_id, "t": title_id, "d": day_ord, "k": op,
          "n": amount if op == "draw" else -amount, "l": json.dumps(lines)}),
        ("MATCH (g:GameState) SET g.finance_state = $s",
         {"s": json.dumps(state)}),
    ])
    try:
        from db import statecraft_books as _sb_tm
        _sb_tm.record_known_delta(conn, title_id, delta_t, day_ord=day_ord, pre_actual_d=treasury - delta_t)
    except Exception as exc:
        print(f"[finance] statecraft book move delta skipped: {exc}")
    out = {"ok": True, "title_id": title_id, "purse": purse, "treasury": treasury}
    if noticed:
        out["noticed"] = noticed
    return out


purse_move = move_coin = treasury_move


def _soul_spend_view(state):
    """What the souls spent and saved at the last account (scarcity v2.14 #4, db/soul_spend.py)."""
    try:
        from db import soul_spend
        return soul_spend.view(state) or None
    except Exception as exc:
        print(f"[finance] souls' spending view skipped: {exc}")
        return None


def _bump_opinions_batch(conn, items):
    """Batched OPINION_OF nudges (exact parity with _bump_opinion, clamped ±100)."""
    moves = {}
    for a, b, dl in items or ():
        if a and b and dl:
            moves[(a, b)] = moves.get((a, b), 0) + int(dl)
    moves = {k: v for k, v in moves.items() if v}
    if not moves:
        return
    try:
        a_ids = sorted({a for a, _ in moves})
        b_ids = sorted({b for _, b in moves})
        have = {}
        for a, b, sc in _rows(conn, "MATCH (a:Character)-[r:OPINION_OF]->(b:Character) "
                                    "WHERE a.id IN $a AND b.id IN $b RETURN a.id, b.id, r.score",
                              {"a": a_ids, "b": b_ids}):
            have[(a, b)] = int(sc or 0)
        upd, new = [], []
        for (a, b), dl in sorted(moves.items()):
            if (a, b) in have:
                upd.append({"a": a, "b": b, "s": max(-100, min(100, have[(a, b)] + dl))})
            else:
                new.append({"a": a, "b": b, "s": max(-100, min(100, dl))})
        if upd:
            conn.execute("UNWIND $rows AS r MATCH (a:Character {id: r.a})-[e:OPINION_OF]->"
                         "(b:Character {id: r.b}) SET e.score = r.s", {"rows": upd})
        if new:
            conn.execute("UNWIND $rows AS r MATCH (a:Character {id: r.a}), (b:Character {id: r.b}) "
                         "CREATE (a)-[:OPINION_OF {score: r.s}]->(b)", {"rows": new})
    except Exception as exc:
        print(f"[finance] opinion batch skipped: {exc}")


def _bump_opinion(conn, a_id, b_id, delta):
    """Nudge OPINION_OF a->b, creating the edge when absent (clamped ±100)."""
    try:
        row = _one(conn, "MATCH (a:Character {id: $a})-[r:OPINION_OF]->"
                         "(b:Character {id: $b}) RETURN r.score",
                   {"a": a_id, "b": b_id})
        if row is not None:
            new = max(-100, min(100, int(row[0] or 0) + delta))
            conn.execute("MATCH (a:Character {id: $a})-[r:OPINION_OF]->"
                         "(b:Character {id: $b}) SET r.score = $s",
                         {"a": a_id, "b": b_id, "s": new})
        else:
            conn.execute("MATCH (a:Character {id: $a}), (b:Character {id: $b}) "
                         "CREATE (a)-[:OPINION_OF {score: $s}]->(b)",
                         {"a": a_id, "b": b_id,
                          "s": max(-100, min(100, delta))})
    except Exception as exc:
        print(f"[finance] opinion bump skipped: {exc}")


# ---------------------------------------------------------------------------
# Read side — the ledger the panel and the API serve
# ---------------------------------------------------------------------------

def _rank_rows_for(conn, cid, rows, is_player):
    """Order [(tid, name, tier, gold)] with the ruler's Realm Treasury top title first."""
    if len(rows) <= 1: return list(rows)
    t_ord = {"Count": 1, "County": 1, "Duke": 2, "Duchy": 2, "King": 3, "Kingdom": 3, "Emperor": 4, "Empire": 4}
    out = list(rows)
    if not is_player:
        out.sort(key=lambda r: (t_ord.get(str(r[2] or ""), 0), str(r[0])), reverse=True); return out
    top_tid, prim_tid = "", ""
    try:
        from db import lieges as _lg; top_tid = str(_lg.top_title(conn, cid) or "")
    except Exception: pass
    try:
        from db import titles as _tt; prim_tid = str((_tt.primary_seat(conn, cid) or ("", ""))[0] or "")
    except Exception: pass
    out.sort(key=lambda r: (-t_ord.get(str(r[2] or ""), 0), 0 if r[0] == top_tid else 1, 0 if r[0] == prim_tid else 1,
                            0 if r[0] in ("title_player_realm", "title_player") else 1, str(r[0])))
    return out


def ranked_held_titles(conn, pid):
    rows = _rows(conn, "MATCH (c:Character {id: $p})-[:HOLDS_TITLE]->(t:TitleNode) RETURN t.id, t.name, t.tier, coalesce(t.gold, 0) ORDER BY t.id", {"p": pid})
    return _rank_rows_for(conn, pid, rows, True)


def top_title_id(conn, cid, *, is_player=None):
    """The ruler's single Realm Treasury title id, or '' when unlanded."""
    if not cid: return ""
    rows = _rows(conn, "MATCH (c:Character {id: $c})-[:HOLDS_TITLE]->(t:TitleNode) RETURN t.id, t.name, t.tier, coalesce(t.gold, 0), 'Player' IN c.roles ORDER BY t.id", {"c": cid})
    if not rows: return ""
    ranked = _rank_rows_for(conn, cid, [r[:4] for r in rows], bool(rows[0][4]) if is_player is None else bool(is_player))
    return str(ranked[0][0]) if ranked else ""


def _sync_consolidated_books(conn, moves):
    """Adjust existing statecraft_books book_bal entries without erasing undiscovered shortfalls."""
    if not moves: return
    try:
        from db import statecraft_books as _sb
        st = _sb.load_state(conn); bb = st.get("book_bal") or {}
        if not bb: return
        changed = False
        for top_id, subs in moves:
            moved_total = sum(int(v) for v in subs.values() if int(v) > 0)
            if moved_total <= 0: continue
            if str(top_id) in bb and isinstance(bb[str(top_id)], dict):
                bb[str(top_id)]["bal_d"] = max(0, int(bb[str(top_id)].get("bal_d") or 0) + moved_total); changed = True
            for sub_id, amt in subs.items():
                if str(sub_id) in bb and isinstance(bb[str(sub_id)], dict):
                    bb[str(sub_id)]["bal_d"] = max(0, int(bb[str(sub_id)].get("bal_d") or 0) - int(amt)); changed = True
        if changed: _sb.save_state(conn, st)
    except Exception as exc: print(f"[finance] statecraft book consolidation sync skipped: {exc}")


def consolidate_for_ruler(conn, ruler_id, *, sync_books=True):
    """Idempotently fold subordinate held TitleNode.gold of `ruler_id` onto their top title."""
    if not ruler_id: return {"top_id": "", "moved_d": 0, "from": {}}
    rows = _rows(conn, "MATCH (c:Character {id: $c})-[:HOLDS_TITLE]->(t:TitleNode) RETURN t.id, t.name, t.tier, coalesce(t.gold, 0), 'Player' IN c.roles ORDER BY t.id", {"c": ruler_id})
    if not rows: return {"top_id": "", "moved_d": 0, "from": {}}
    ranked = _rank_rows_for(conn, ruler_id, [r[:4] for r in rows], bool(rows[0][4]))
    top_id, subs = str(ranked[0][0]), {str(r[0]): int(r[3]) for r in ranked[1:] if int(r[3]) > 0}
    if not subs: return {"top_id": top_id, "moved_d": 0, "from": {}}
    moved = sum(subs.values())
    conn.execute("MATCH (t:TitleNode {id: $t}) SET t.gold = coalesce(t.gold, 0) + $d", {"t": top_id, "d": moved})
    conn.execute("UNWIND $ids AS tid MATCH (t:TitleNode {id: tid}) SET t.gold = 0", {"ids": sorted(subs)})
    if sync_books: _sync_consolidated_books(conn, [(top_id, subs)])
    return {"top_id": top_id, "moved_d": moved, "from": subs}


def consolidate_ruler_treasuries(conn, *, sync_books=True):
    """Idempotently unify every living ruler's held titles onto their top-title Realm Treasury."""
    by_holder = {}
    for cid, is_p, tid, tname, tier, gold in _rows(
            conn, "MATCH (c:Character)-[:HOLDS_TITLE]->(t:TitleNode) WHERE coalesce(c.is_dead, false) = false "
                  "RETURN c.id, 'Player' IN c.roles, t.id, t.name, t.tier, coalesce(t.gold, 0) ORDER BY c.id, t.id"):
        by_holder.setdefault(cid, (bool(is_p), []))[1].append((tid, tname, tier, int(gold or 0)))
    adds, zeros, book_moves, moved_total = [], [], [], 0
    for cid, (is_p, grp) in sorted(by_holder.items()):
        if len(grp) <= 1: continue
        ranked = _rank_rows_for(conn, cid, grp, is_p)
        top_id, subs = str(ranked[0][0]), {str(r[0]): int(r[3]) for r in ranked[1:] if int(r[3]) > 0}
        if not subs: continue
        amt = sum(subs.values()); moved_total += amt
        adds.append({"id": top_id, "d": amt}); zeros.extend(sorted(subs)); book_moves.append((top_id, subs))
    if adds:
        conn.execute("UNWIND $rows AS r MATCH (t:TitleNode {id: r.id}) SET t.gold = coalesce(t.gold, 0) + r.d", {"rows": adds})
        conn.execute("UNWIND $ids AS tid MATCH (t:TitleNode {id: tid}) SET t.gold = 0", {"ids": zeros})
    if sync_books:
        if book_moves: _sync_consolidated_books(conn, book_moves)
        try:
            from db import treasury_chest as _tc_c; _tc_c.retire_lost(conn)
        except Exception as exc: print(f"[finance] subordinate chest cleanup skipped: {exc}")
    return {"rulers": len(adds), "moved_d": moved_total}


def ledger_view(conn, pid):
    """Everything the Coffers panel shows: purse, unified Realm Treasury + each held title's
    larder-band/tax/arrears, and the recent accounts."""
    consolidate_for_ruler(conn, pid)
    prow = _one(conn, "MATCH (c:Character {id: $p}) RETURN coalesce(c.gold, 0)",
                {"p": pid})
    state = _load_state(conn)
    from db import econ as _econ, finance_works as _fw_lv, statecraft_books as _sb_lv, treasury_chest as _tc
    econ_st = _econ.load(conn)
    if not (econ_st.get("counties") or {}):
        _econ.ensure_seeded(conn, econ_st)
    _td_r = _one(conn, "MATCH (g:GameState) RETURN g.current_date")
    _td = _td_r[0] if _td_r and _td_r[0] else datetime.date(1066, 1, 1)
    _td = (_td.date() if hasattr(_td, "date") else _td).toordinal()
    ranked = ranked_held_titles(conn, pid)
    _cap_c = {}
    if ranked:
        for _cr in _rows(conn, "MATCH (t:TitleNode)-[:CAPITAL_LOCATION]->(c:LocationNode {type: 'County'}) "
                               "WHERE t.id IN $tids RETURN t.id, c.id ORDER BY t.id, c.id",
                         {"tids": [r[0] for r in ranked]}):
            _cap_c.setdefault(_cr[0], _cr[1])
    titles = []
    for r in ranked:
        tid = r[0]
        seat = _seat_fort(conn, tid)
        larder = None
        if seat:
            lrow = _one(conn, "MATCH (l:LocationNode {id: $id}) RETURN "
                              "coalesce(l.larder, -1)", {"id": seat})
            # a county castle that is not the lord's seat keeps its larder in its barn only (the
            # LocationNode facade is struck for the top title's seat alone: comb b8), so the barn is
            # read BEFORE the facade is required
            if seat in (econ_st.get("barns") or {}):
                larder = fm.larder_band(_econ.barn_food_pd(econ_st, seat))
            elif lrow and int(lrow[0]) >= 0:
                larder = fm.larder_band(int(lrow[0]))
        actual_g = int(r[3])
        try:
            bb = _sb_lv.book_balance_of(conn, tid, now_day=_td, actual_d=actual_g)
        except Exception:
            bb = {"bal_d": actual_g, "reconciled_day": _td, "shortfall_known_d": 0, "shortfall_note": ""}
        book_d = int(bb.get("bal_d", actual_g))
        titles.append({
            "id": tid, "name": r[1], "tier": r[2], "treasury_d": book_d,
            "treasury_s": fm.fmt_lsd(book_d),
            "actual_gold_d": actual_g,
            "book_balance_d": book_d,
            "book_balance_s": fm.fmt_lsd(book_d),
            "book_reconciled_day": int(bb.get("reconciled_day") or 0),
            "shortfall_known_d": int(bb.get("shortfall_known_d") or 0),
            "shortfall_note": str(bb.get("shortfall_note") or ""),
            "larder": larder,
            "tax_rate": (state.get("tax") or {}).get(tid, "customary"),
            "arrears_months": int((state.get("arrears") or {}).get(tid, 0)),
            "treasury_room": _tc.treasury_room_for_title(conn, pid, tid),
        })
        # the last account's coin render (review-fix B1): due from the commons (and the mine's
        # share, struck from the seam), what the reeves gathered, and what the folk could not pay
        _rl = (state.get("render_last") or {}).get(tid) or {}
        _cid = _cap_c.get(tid, "")
        titles[-1].update({
            "render_month": str(_rl.get("mkey") or ""),
            "render_due_d": int(_rl.get("due_d") or 0),
            "render_paid_d": int(_rl.get("paid_d") or 0),
            "render_short_d": int(_rl.get("short_d") or 0),
            "render_mine_d": int(_rl.get("mine_d") or 0),
            "county_id": _cid,
            "county_buildings": _fw_lv.county_buildings_view(conn, _cid, econ_st=econ_st) if _cid else [],
        })
    tids = [t["id"] for t in titles]
    accounts = []
    if tids:
        # crime-flow FR1 (Neon [9]): an opening crime's own keyed line (`opening_chest_*`,
        # `opening_skim_*`) is hidden while the crime is unsurfaced: the book shows it from the
        # moment the lord is told, never before (the count on Day 2 is before the word on Day 3)
        _hide_open = False
        try:
            from db import opening_hook as _oh_l
            _hide_open = not _oh_l.is_surfaced(_oh_l._player_county_blob(conn)[2])
        except Exception:
            _hide_open = False
        for r in _rows(conn, "MATCH (l:LedgerNode) WHERE l.title_id IN $tids AND l.day <= $td "
                             "RETURN l.id, l.title_id, l.day, l.kind, l.net, "
                             "l.lines ORDER BY l.day DESC, l.id DESC LIMIT 40",
                       {"tids": tids, "td": int(_td)}):
            if _hide_open and "|opening_" in str(r[0] or ""):
                continue
            try:
                lines = json.loads(r[5] or "[]")
            except Exception:
                lines = []
            day = datetime.date.fromordinal(int(r[2]))
            accounts.append({
                "id": r[0], "title_id": r[1],
                "date_s": f"{day.day} {fm.MONTH_NAMES[day.month - 1]} {day.year}",
                "kind": r[3], "net_d": int(r[4]), "net_s": fm.fmt_lsd(int(r[4])),
                "lines": [{"label": l.get("label", ""),
                           "amount_d": int(l.get("amount", 0)),
                           "amount_s": fm.fmt_lsd(int(l.get("amount", 0)))}
                          for l in lines],
            })
    # A standing geld demand (M3) — the panel shows it; the letter said it.
    geld = None
    pending = (state.get("geld") or {}).get("pending")
    if pending:
        geld = {"amount_d": int(pending["amount"]),
                "amount_s": fm.fmt_lsd(int(pending["amount"])),
                "day": int(pending["day"]),
                "pled": bool(pending.get("pled"))}
    _pid2, _top, liege_top, _lh = _player_top_and_liege(conn)
    try:
        from db import wages_pay as _wpv
        wages_view = _wpv.view(conn, state, pid)
    except Exception as exc:
        print(f"[finance] wages view skipped: {exc}")
        wages_view = None
    # the kin of the house and what each expects (scarcity v2.15 G, db/portions.py)
    try:
        from db import portions as _ptv
        _ptop = titles[0] if titles else None
        portions_view = _ptv.view(conn, state, pid, _econ.world_date(conn)[1],
                                  seat=(_seat_fort(conn, _ptop["id"]) if _ptop else None))
    except Exception as exc:
        print(f"[finance] portions view skipped: {exc}")
        portions_view = None
    # the castles beyond his seat: each one's castellan, the souls he could name, the garrison (scarcity
    # v2.17, db/castellans.py)
    try:
        from db import castellans as _csv
        castles_view = _csv.view(conn, state, pid, _econ.world_date(conn)[1])
    except Exception as exc:
        print(f"[finance] castles view skipped: {exc}")
        castles_view = None
    # the player's barns, what each holds and could sell, and his standing order on them (v2.19)
    try:
        from db import castellans as _csb2
        barns_view = _csb2.barns_view(conn, state, pid, econ_st)
    except Exception as exc:
        print(f"[finance] barns view skipped: {exc}")
        barns_view = None
    _realm = titles[0] if titles else None
    return {
        "wages": wages_view,
        "barns": barns_view,
        "soul_spend": _soul_spend_view(state),
        "portions": portions_view,
        "castles": castles_view,
        "purse_d": int(prow[0]) if prow else 0,
        "purse_s": fm.fmt_lsd(int(prow[0]) if prow else 0),
        "purse_compact": fm.fmt_lsd_compact(int(prow[0]) if prow else 0),
        "realm_title_id": _realm["id"] if _realm else "",
        "realm_title_name": _realm["name"] if _realm else "",
        "realm_treasury_d": int(_realm["treasury_d"]) if _realm else 0,
        "realm_treasury_s": _realm["treasury_s"] if _realm else fm.fmt_lsd(0),
        "titles": titles,
        "accounts": accounts,
        "geld": geld,
        "is_crown": liege_top is None and bool(titles),
    }
