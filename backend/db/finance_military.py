"""
finance_military.py — the military placeholder (Finances II, D6): a budget
line that bites.

Doctrine: the war engine still fights with abstract banners; this module makes
the MARSHAL'S DEMAND FOR COIN real and gives banditry a counter, until the
military epic replaces these numbers with bodies. Per-title facts live in ONE
place — `finance_state["military"][title_id] = {retinue, drill, walls, patrol,
escort}` — filled by default on first touch (no migration, no WORLD_REVISION).
The retinue starts at the title's static `household_knight` quota and
REPLACES that quota's knight wage (no double billing: the orchestrator takes
`quota_knight_wage` off `_wage_quota` and bills the retinue here instead).
Patrol and escort are men assigned OUT of the retinue — they still cost and
are not in the hall or at a muster. `walls` is only ever raised by the works
module, through `add_walls`.

Hysteresis, as the tax has it: every knob is charged for the month in force
and its `*_next` is promoted AFTER the charge (`promote`, called by the
orchestrator). A lowered retinue pays nobody off mid-month; a raised one is
hired at once (the earnest is a month of the new wage bill in the coffers) and
is charged at the next account like any other man in the hall.

`month_step` writes nothing: coin goes out as the waterfall's "retinue" and
"drill" slots, the larder draw and the FACTS line as flags. The readers at the
foot are pure and take the `finance_state` dict — they are what war_engine
reads for edge, garrison, supply, walls and the knight cap.
"""
import datetime
import json
import zlib

from db import econ_catalog as ec
from db import finance_model as fm

# --- The numbers -------------------------------------------------------------
RETINUE_WAGE = fm.WAGE_BY_ROLE["household_knight"]   # pence a man a month
LARDER_DAYS_PER_MAN = 15            # person-days a man eats from stores a month
COMPANY_ARMS_CRATES = 2             # arms crates a raised company takes from the county store (scarcity v2.2g)
ARMS_IMPORT_SURCHARGE_X = 2         # ...else the lord pays this many times a crate's base price to have it brought in
BARRACKS_CAP_BONUS = 3              # the barracks work (D1) raises the cap by 3
RETINUE_CAP_BY_TIER = (0, 3, 6, 10, 16)  # Baron 0, Count 3, Duke 6, King 10, Emperor 16 (D1)
WALLS_MAX = 3                       # walls 0..3, only by the works module

DRILL_LEVELS = ("none", "some", "hard")
DRILL_COST_M = {"none": 0, "some": 120, "hard": 360}      # pence a month
DRILL_EDGE = {"none": 0.0, "some": 0.5, "hard": 1.0}      # war edge points
TIER_RETINUE_STEPS = (0, 25, 50, 75, 100)
TIER_RETINUE_WAGE_PER_BANNER = 2                          # pence/banner/month (Duke 280d, King 640d, Emperor 1120d)
DEFAULT_READINESS, STABLES_HORSE_UPKEEP_MULT = 0.25, 0.85
DRILL_READINESS_DELTA = {"none": -0.10, "some": 0.15, "hard": 0.30}
_COMPANY_TRICKLE_HIRE, _COMPANY_TRICKLE_MONTH = 4, 2
_COMPANY_SKIP_ROLES = frozenset({
    "player", "lord", "lady", "king", "queen", "duke", "duchess", "count", "countess", "baron",
    "baroness", "household knight", "captain of the guard", "guard sergeant", "watch sergeant",
    "guard", "gate guard", "watchman", "town guard", "sheriff", "reeve", "mayor", "master of works",
    "shadow", "contact", "steward", "chancellor", "marshal", "spymaster", "seneschal", "chaplain",
    "court chaplain", "lord's chaplain", "bishop", "priest", "abbot", "abbess", "monk", "nun",
})

GARRISON_PER_MAN = 25               # siege garrison, per sworn man
SUPPLY_PER_WALL = 15                # siege supply days, per level of walls
WALLS_PER_LEVEL = 0.25              # assault walls factor, per level

ARREARS_SULLEN = 1                  # months unpaid: the hall sits sullen
ARREARS_SULLEN_OPINION = -5         # opinion fall toward the lord per sullen month
ARREARS_DESERT = 2                  # months unpaid: one man leaves a month

# The trained companies (military options, plans/military-options.md section 4).
# A TABLE: a new kind of unit is a row. Wages are pence a month. A kind is open
# to the lord when ONE of its needs_work is built (and standing) in the county
# the company is raised from.
COMPANY_KINDS = {
    "spears": {"size": 20, "wage": 200, "edge": 0.25,
               "needs_work": ("barracks", "muster_yard"), "label": "spears"},
    "bows": {"size": 20, "wage": 220, "edge": 0.30,
             "needs_work": ("muster_yard",), "label": "bows"},
    "horse": {"size": 10, "wage": 300, "edge": 0.40,
              "needs_work": ("stables",), "label": "horse"},
}
COMPANY_LABEL = "Companies"          # its own ledger line, never the retinue's

# Where a company of a given work may be raised: the home's kind of place.
_WORK_SITE_TYPES = {"barracks": ("Fortification",),
                    "armoury": ("Fortification",),
                    "muster_yard": ("Settlement",),
                    "stables": ("Fortification", "Village")}

SULLEN_LINE = "the knights sit sullen in the hall"
AWAY_LINE = "some of the household knights are away from the hall on the lord's errands"
MARSHAL_SKIM_MIN, MARSHAL_SKIM_SPAN = 0.08, 0.07    # 8-15% of monthly retinue/garrison wages
_MARSHAL_ALIBI_LABELS = {"extra_watch": "Extra road watchmen", "lost_mounts": "Remounts and harness",
                         "sick_pay": "Garrison sick-pay"}


# ---------------------------------------------------------------------------
# The retinue's cap and starting value — from the static quota
# ---------------------------------------------------------------------------

def _household_tier(tier):
    """A title tier ('Count'…) or a household tier (1..5) -> household tier."""
    if isinstance(tier, int):
        return max(1, min(5, tier))
    return fm.HOUSEHOLD_TIER.get(tier, 2)


def base_retinue_cap(tier):
    """The static `household_knight` quota of a household of this tier — the
    same table `finance_engine._wage_quota` bills (durable, never the live
    roster)."""
    from db.household_generator import ROLE_CATALOG
    counts = ROLE_CATALOG["household_knight"]["counts"]
    return int(counts[_household_tier(tier) - 1])


def retinue_cap(state, title_id, tier, barracks_built):
    """The player's sworn knight count is uncapped (K1: coin and reputation are
    the limits). Kept with its four-argument signature so legacy callers see
    `None` rather than a hard cap."""
    return None


def quota_knight_wage(tier):
    """The pence a month the static quota already bills for its household
    knights — what `_wage_quota` must NOT charge any more, since the retinue
    is billed here instead."""
    return base_retinue_cap(tier) * RETINUE_WAGE


def _blob_has_work(blob, key):
    b = (((blob or {}).get("works") or {}).get("built") or {}).get(key)
    return isinstance(b, dict) and int(b.get("condition", 100)) > 0

def _blob_has_barracks(blob): return _blob_has_work(blob, "barracks")

def _company_has_stables(conn, title_id, c):
    if not isinstance(c, dict) or c.get("kind") != "horse": return False
    if conn is None: return bool(c.get("has_stables"))
    if c.get("home_loc"):
        crow = _one(conn, "MATCH (ct:LocationNode {type: 'County'})-[:CONTAINS]->(l:LocationNode {id: $l}) RETURN ct.blob ORDER BY ct.id LIMIT 1", {"l": c["home_loc"]})
        if crow and crow[0]:
            try: return _blob_has_work(json.loads(crow[0]), "stables")
            except (TypeError, ValueError): pass
    return bool(c["has_stables"]) if "has_stables" in c else _blob_has_work(_seat_county_blob(conn, title_id), "stables")

def company_wage(c, has_stables=None):
    base = int(COMPANY_KINDS[c["kind"]]["wage"])
    st = bool(c.get("has_stables")) if has_stables is None else bool(has_stables)
    return int(round(base * STABLES_HORSE_UPKEEP_MULT)) if (c.get("kind") == "horse" and st) else base


def _seat_county_blob(conn, title_id):
    """Return the parsed county blob for `title_id`'s seat county (resolving
    the seat fort's county first for Duke/King top titles, then falling back to
    `realm_seat_county` and `CAPITAL_LOCATION`)."""
    if conn is None or not title_id:
        return {}
    try:
        from db import knights
        fort_id = knights.seat_fort_of(conn, title_id)
        if fort_id:
            crow = _one(
                conn,
                "MATCH (c:LocationNode {type: 'County'})-[:CONTAINS]->"
                "(f:LocationNode {id: $f}) RETURN c.blob, c.id ORDER BY c.id LIMIT 1",
                {"f": fort_id},
            )
            if crow and crow[0]:
                blob = json.loads(crow[0])
                if isinstance(blob, dict):
                    return blob
        else:
            from db import manpower as _manpower
            seat_cid = _manpower.realm_seat_county(conn, title_id)
            if seat_cid:
                crow = _one(
                    conn,
                    "MATCH (c:LocationNode {id: $c}) RETURN c.blob, c.id ORDER BY c.id LIMIT 1",
                    {"c": seat_cid},
                )
                if crow and crow[0]:
                    blob = json.loads(crow[0])
                    if isinstance(blob, dict):
                        return blob
    except Exception:
        pass
    row = _one(conn, "MATCH (t:TitleNode {id: $t})-[:CAPITAL_LOCATION]->"
                     "(l:LocationNode) RETURN l.blob, l.id ORDER BY l.id LIMIT 1",
               {"t": title_id})
    if not row or not row[0]:
        return {}
    try:
        blob = json.loads(row[0])
        return blob if isinstance(blob, dict) else {}
    except (TypeError, ValueError):
        return {}


def _seat_military_adders(conn, title_id):
    from db import finance_works
    return finance_works.military_adders(_seat_county_blob(conn, title_id))


def has_barracks(conn, title_id):
    """Barracks in the title's seat county (resolves the seat fort's county so
    a Duke/King top title finds its seat county's barracks; falls back to
    CAPITAL_LOCATION)."""
    if conn is None or not title_id:
        return False
    return _blob_has_barracks(_seat_county_blob(conn, title_id))


# ---------------------------------------------------------------------------
# State
# ---------------------------------------------------------------------------

def military_of(state, title_id, tier="Count"):
    """The title's military book, filled with defaults on first touch. `tier`
    only matters when the entry is being created (it sets the starting
    retinue from the quota); the works module's counties are Count titles."""
    book = state.setdefault("military", {})
    m = book.get(title_id)
    if not isinstance(m, dict):
        m = book[title_id] = {}
    m.setdefault("retinue", base_retinue_cap(tier))
    m.setdefault("drill", "none")
    m.setdefault("walls", 0)
    m.setdefault("patrol", 0)
    m.setdefault("escort", 0)
    return m


def add_walls(state, title_id, tier="Count"):
    """One more level of walls, to the cap. The ONLY writer of `walls` — the
    works module calls it when a `walls` work completes. Returns the level."""
    m = military_of(state, title_id, tier)
    m["walls"] = min(WALLS_MAX, int(m["walls"]) + 1)
    return m["walls"]


def _trim_away(m):
    """Men sent out cannot outnumber the men sworn: escort comes home first,
    then patrol."""
    ret = int(m["retinue"])
    over = int(m["patrol"]) + int(m["escort"]) - ret
    if over > 0:
        cut = min(over, int(m["escort"]))
        m["escort"] = int(m["escort"]) - cut
        if isinstance(m.get("escort_cids"), list):
            m["escort_cids"] = m["escort_cids"][:int(m["escort"])]
        m["patrol"] = max(0, int(m["patrol"]) - (over - cut))
        if isinstance(m.get("patrol_cids"), list):
            m["patrol_cids"] = m["patrol_cids"][:int(m["patrol"])]
    if "hall" in m:
        m["hall"] = max(0, int(m["retinue"]) - int(m["patrol"]) - int(m["escort"]))


def promote(state, title_id):
    """Bind the pending retinue and drill — called by the orchestrator AFTER
    the month's charge, so a day-30 flip buys nothing. For a live player
    roster (where knights are real souls), the steward's wage-cap trim already
    ran in `month_step`, so `promote` never overwrites `retinue`."""
    m = (state.get("military") or {}).get(title_id)
    if not isinstance(m, dict):
        return
    mig = state.get("knights_migrated") if isinstance(state, dict) else None
    is_live_roster = bool(isinstance(mig, dict) and mig.get(title_id))
    if "retinue_next" in m:
        nxt = max(0, int(m.pop("retinue_next")))
        if not is_live_roster:
            m["retinue"] = nxt
    if "drill_next" in m:
        level = m.pop("drill_next")
        if level in DRILL_LEVELS:
            m["drill"] = level
    if "tier_retinue_pct_next" in m:
        nxt_pct = _snap_tier_retinue_pct(m.pop("tier_retinue_pct_next"))
        if nxt_pct is not None:
            m["tier_retinue_pct"] = nxt_pct
    if not is_live_roster:
        _trim_away(m)


# ---------------------------------------------------------------------------
# Small helpers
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


def _as_int(x):
    """An int from a request value, or None when it is not a whole number."""
    if isinstance(x, bool):
        return None
    try:
        f = float(x)
    except (TypeError, ValueError):
        return None
    return int(f) if f == int(f) else None


def _held(conn, pid, title_id):
    """(tier, treasury) of a title the player holds, else None."""
    row = _one(conn, "MATCH (c:Character {id: $p})-[:HOLDS_TITLE]->"
                     "(t:TitleNode {id: $t}) RETURN t.tier, coalesce(t.gold, 0)",
               {"p": pid, "t": title_id})
    return (row[0] or "Count", int(row[1])) if row else None


def _plural(n, one, many):
    return one if n == 1 else many


def _today_ord(conn):
    if conn is None:
        return 0
    row = _one(conn, "MATCH (g:GameState) RETURN g.current_date")
    d = row[0] if row and row[0] else None
    if hasattr(d, "date"):
        d = d.date()
    return d.toordinal() if hasattr(d, "toordinal") else 0


# ---------------------------------------------------------------------------
# The lord's three acts
# ---------------------------------------------------------------------------

def set_retinue(conn, pid, title_id, n):
    """For the player, the knights ARE the retinue:
      - Raising (`n > cur`) sends word for a hedge knight
        (`knights_make.hedge_knight_offer`), gated on a month's wages
        in the coffers (uncapped in K1).
      - Lowering (`n < cur`) lets the least-regarded `'hall'` knight(s) go
        (`knights_make.let_go`).
    """
    from db import finance_engine as fe
    from db import knights
    held = _held(conn, pid, title_id)
    if not held:
        return {"ok": False, "error": "that seal is not yours"}
    tier, treasury = held
    n = _as_int(n)
    if n is None or n < 0:
        return {"ok": False, "error": "a number of men must be named"}
    state = fe._load_state(conn)
    knights.migrate_player(conn, state, title_id)
    knights.sync(conn, state, title_id)
    cap = None
    m = military_of(state, title_id, tier)
    cur = int(m["retinue"])
    day = _today_ord(conn)
    if n > cur:
        if treasury < n * RETINUE_WAGE:
            return {"ok": False, "error": "the coffers do not hold a month's "
                                          "wages for so many"}
        m.pop("retinue_next", None)
        fe._save_state(conn, state)
        offer = None
        try:
            from db import knights_make
            offer = knights_make.hedge_knight_offer(conn, pid, day)
        except ImportError:
            state = fe._load_state(conn)
            state.setdefault("pending_hedge_knights", {})[title_id] = {
                "lord_id": pid, "title_id": title_id, "day": int(day),
            }
            fe._save_state(conn, state)
            offer = {"ok": True, "status": "queued", "day": int(day)}
        except Exception as exc:
            print(f"[military] hedge_knight_offer failed: {exc}")
            offer = {"ok": False, "error": str(exc)}
        if isinstance(offer, dict) and offer.get("ok") is False:
            return {
                "ok": False,
                "error": str(offer.get("error") or offer.get("reason")
                             or "no hedge knight could be sent for"),
                "offer": offer,
            }
        state = fe._load_state(conn)
        knights.sync(conn, state, title_id)
        m = military_of(state, title_id, tier)
        fe._save_state(conn, state)
        return {
            "ok": True,
            "retinue": int(m["retinue"]),
            "retinue_next": m.get("retinue_next"),
            "cap": cap,
            "offer": offer,
            "note": "The marshal sends word to the roads for a hedge knight.",
        }
    if n == cur:
        m.pop("retinue_next", None)
        fe._save_state(conn, state)
        return {
            "ok": True,
            "retinue": int(m["retinue"]),
            "retinue_next": None,
            "cap": cap,
            "note": "The hall stands as it is.",
        }
    hall_knights = [k for k in knights.roster(conn, title_id, state=state)
                    if k["duty"] == "hall"]
    cut = cur - n
    if len(hall_knights) < cut:
        return {
            "ok": False,
            "error": "no household knight stands idle in the hall to let go",
        }
    let_go_cids = []
    let_go_names = []
    fe._save_state(conn, state)
    for _ in range(cut):
        st_cur = fe._load_state(conn)
        picked = knights.least_regarded_knight(
            conn, title_id, state=st_cur, hall_only=True
        )
        if not picked:
            break
        k_cid, k_name = picked["cid"], picked["name"]
        try:
            from db import knights_make
            lg_res = knights_make.let_go(conn, pid, k_cid, day)
            if isinstance(lg_res, dict) and lg_res.get("ok") is False:
                return {
                    "ok": False,
                    "error": str(lg_res.get("error") or lg_res.get("reason")
                                 or "could not let knight go"),
                }
        except ImportError:
            knights.desert_one(conn, title_id, cid=k_cid)
            fe._bump_opinion(conn, k_cid, pid, -15)
        st_after = fe._load_state(conn)
        if any(k["cid"] == k_cid for k in knights.roster(conn, title_id, state=st_after)):
            knights.desert_one(conn, title_id, cid=k_cid, state=st_after)
        knights.sync(conn, st_after, title_id)
        fe._save_state(conn, st_after)
        let_go_cids.append(k_cid)
        let_go_names.append(k_name)
    state = fe._load_state(conn)
    knights.sync(conn, state, title_id)
    m = military_of(state, title_id, tier)
    m.pop("retinue_next", None)
    fe._save_state(conn, state)
    verb = "has" if len(let_go_names) == 1 else "have"
    note = f"{', '.join(let_go_names)} {verb} been let go from the hall."
    return {
        "ok": True,
        "retinue": int(m["retinue"]),
        "retinue_next": m.get("retinue_next"),
        "cap": cap,
        "let_go": let_go_cids,
        "note": note,
    }


def set_drill(conn, pid, title_id, level):
    """How hard the men are drilled. Binds from the next month."""
    from db import finance_engine as fe
    if level not in DRILL_LEVELS:
        return {"ok": False, "error": "no such drill"}
    held = _held(conn, pid, title_id)
    if not held:
        return {"ok": False, "error": "that seal is not yours"}
    state = fe._load_state(conn)
    m = military_of(state, title_id, held[0])
    if level == m["drill"]:
        m.pop("drill_next", None)
    else:
        m["drill_next"] = level
    fe._save_state(conn, state)
    return {"ok": True, "drill": m["drill"], "drill_next": m.get("drill_next"),
            "note": "The marshal notes it; the drill binds from the next month."}


def _snap_tier_retinue_pct(pct):
    v = _as_int(pct)
    if v is None or v < 0 or v > 100:
        return None
    return min(TIER_RETINUE_STEPS, key=lambda s: (abs(s - v), s))


def tier_retinue_pct_of(state, tid, default=100):
    m = _book(state, tid) if isinstance(state, dict) else None
    if not m or m.get("tier_retinue_pct") is None:
        return int(default)
    return int(m["tier_retinue_pct"])


def tier_retinue_pct_next_of(state, tid):
    m = _book(state, tid) if isinstance(state, dict) else None
    if not m or m.get("tier_retinue_pct_next") is None:
        return None
    return int(m["tier_retinue_pct_next"])


def tier_retinue_cost_month(conn, state, tid, tier, pct=None, *, holder_id=None, is_top=None):
    from db import manpower as _mp
    banners = _mp.tier_retinue_banners(
        conn, tid, tier, fin_state=state, holder_id=holder_id, is_top=is_top, pct=pct)
    return int(banners) * TIER_RETINUE_WAGE_PER_BANNER


def set_tier_retinue(conn, pid, tid, pct, *, apply_now=False):
    """Set the standing tier retinue share (0/25/50/75/100%). Binds from next
    month via `promote()` unless `apply_now=True`."""
    from db import finance_engine as fe, manpower as _mp
    snapped = _snap_tier_retinue_pct(pct)
    if snapped is None:
        return {"ok": False, "error": "invalid standing retinue percentage"}
    held = _held(conn, pid, tid)
    if not held:
        return {"ok": False, "error": "that seal is not yours"}
    tier = held[0]
    if int(_mp.TIER_RETINUE_BANNERS.get(str(tier or ""), 0)) <= 0 \
            or not _mp._is_holder_top_title(conn, tid, tier):
        return {"ok": False, "error": "this title keeps no standing tier retinue"}
    state = fe._load_state(conn)
    m = military_of(state, tid, tier)
    cur = tier_retinue_pct_of(state, tid)
    if apply_now:
        m["tier_retinue_pct"] = snapped
        m.pop("tier_retinue_pct_next", None)
        fe._save_state(conn, state)
        mst = _mp.load_state(conn)
        _mp.sync_strength(conn, mst, tid, company_men=company_men(state, tid))
        _mp.save_state(conn, mst)
    else:
        if snapped == cur:
            m.pop("tier_retinue_pct_next", None)
        else:
            m["tier_retinue_pct_next"] = snapped
        fe._save_state(conn, state)
    return {
        "ok": True,
        "tier_retinue_pct": tier_retinue_pct_of(state, tid),
        "tier_retinue_pct_next": tier_retinue_pct_next_of(state, tid),
        "note": ("The standing retinue is adjusted at once." if apply_now
                 else "The marshal notes it; the standing retinue binds from the next month."),
    }


def assign(
    conn,
    pid,
    title_id,
    patrol=0,
    escort=0,
    patrol_cids=None,
    escort_cids=None,
    county_id=None,
    duty=None,
    cid=None,
):
    """Send men out of the hall — to patrol the roads, to escort trains.
    Together they cannot outnumber the sworn knights at home.

    K4: assigning a knight to patrol launches a `kind='knight_patrol'` circuit
    over the county's settlements/villages (~10 days out, 4 days home).
    Recalling a patrolling knight who is out (`assign(..., 'hall')` or removing
    him from `patrol_cids`) does NOT teleport him: he gets a `'recalled'`
    state, rides home over days, and becomes `'hall'` when he arrives."""
    from db import finance_engine as fe
    from db import knights

    # Support per-knight duty calls:
    #   assign(conn, pid, title_id, cid, "hall")
    #   assign(conn, pid, cid, "hall")
    #   assign(conn, pid, title_id, "hall")
    explicit_hall_cids = set()
    if isinstance(escort, str) and escort.strip().lower() in ("hall", "patrol", "escort"):
        duty = escort.strip().lower()
        if isinstance(patrol, str) and patrol.strip():
            cid = patrol.strip()
        patrol, escort = 0, 0
    elif isinstance(patrol, str) and patrol.strip().lower() in ("hall", "patrol", "escort"):
        duty = patrol.strip().lower()
        if isinstance(escort, str) and escort.strip() and escort.strip().lower() not in ("hall", "patrol", "escort"):
            cid = escort.strip()
        elif not _held(conn, pid, title_id):
            cid = str(title_id or "").strip()
            title_id = knights.top_title_of(conn, pid) or title_id
        patrol, escort = 0, 0

    held = _held(conn, pid, title_id)
    if not held:
        return {"ok": False, "error": "that seal is not yours"}

    top_tid = knights.top_title_of(conn, pid) or title_id
    top_held = _held(conn, pid, top_tid) or held
    if not county_id and title_id:
        county_id = knights.patrol_county_of(conn, None, title_id=title_id)

    state = fe._load_state(conn)
    knights.migrate_player(conn, state, top_tid)
    knights.sync(conn, state, top_tid)
    m = military_of(state, top_tid, top_held[0])
    ros = knights.roster(conn, top_tid, state=state)
    home_cids = [k["cid"] for k in ros
                 if k["duty"] not in ("captive", "riding", "with_lord")]
    avail_n = len(home_cids)

    prev_patrol = [c for c in (m.get("patrol_cids") or []) if c in home_cids]
    prev_escort = [c for c in (m.get("escort_cids") or []) if c in home_cids]

    if duty in ("hall", "patrol", "escort"):
        if cid:
            if cid not in home_cids:
                k_row = next((k for k in ros if k["cid"] == cid), None)
                subj = "She" if (k_row and k_row.get("gender") == "Female") else "He"
                return {"ok": False, "error": f"{subj} is away from the keep and cannot be assigned."}
            p_list = [c for c in prev_patrol if c != cid]
            e_list = [c for c in prev_escort if c != cid]
            if duty == "patrol":
                p_list.append(cid)
            elif duty == "escort":
                e_list.append(cid)
            else:
                explicit_hall_cids.add(cid)
        else:
            if duty == "hall":
                explicit_hall_cids.update(prev_patrol)
                p_list, e_list = [], []
            elif duty == "patrol":
                p_list, e_list = list(home_cids), []
            else:
                p_list, e_list = [], list(home_cids)
        patrol_cids, escort_cids = p_list, e_list
        patrol, escort = len(p_list), len(e_list)
    else:
        patrol, escort = _as_int(patrol), _as_int(escort)
        if patrol is None or escort is None or patrol < 0 or escort < 0:
            return {"ok": False, "error": "a number of men must be named"}
        if patrol_cids is not None or escort_cids is not None:
            p_list = [c for c in (patrol_cids or []) if c in home_cids]
            e_list = [c for c in (escort_cids or []) if c in home_cids and c not in p_list]
            patrol, escort = len(p_list), len(e_list)
        if patrol + escort > avail_n:
            return {"ok": False, "error": f"only {avail_n} household "
                                          f"{_plural(avail_n, 'knight', 'knights')} "
                                          "in the hall to send"}
        if patrol_cids is None and escort_cids is None:
            cur_p = [c for c in prev_patrol if c in home_cids][:patrol]
            for c in home_cids:
                if len(cur_p) >= patrol:
                    break
                if c not in cur_p:
                    cur_p.append(c)
            cur_e = [c for c in prev_escort
                     if c in home_cids and c not in cur_p][:escort]
            for c in home_cids:
                if len(cur_e) >= escort:
                    break
                if c not in cur_p and c not in cur_e:
                    cur_e.append(c)
            p_list, e_list = cur_p, cur_e

    patrol_out = knights.patrol_out_map(conn)
    cur_day, _ = knights._current_day_ord_and_min(conn)
    rest_map = m.get("patrol_rest_until") or {}
    rec_list = [c for c in (m.get("recalled_cids") or []) if c in patrol_out]

    # Knights newly or still assigned to patrol
    for c in p_list:
        if county_id:
            m.setdefault("patrol_counties", {})[c] = str(county_id)
        if c in rec_list:
            rec_list = [x for x in rec_list if x != c]
        if c in patrol_out:
            knights.start_patrol(conn, c, title_id=top_tid, county_id=county_id, state=state, day_ord=cur_day)
        elif cur_day >= int(rest_map.get(c, 0) or 0):
            j_started = knights.start_patrol(
                conn, c, title_id=top_tid, county_id=county_id, state=state, day_ord=cur_day
            )
            if j_started is not None:
                patrol_out[c] = j_started

    # Knights removed from patrol who are currently out on a patrol journey
    removed_from_patrol = [c for c in prev_patrol if c not in p_list]
    for c_out in list(patrol_out.keys()):
        if c_out in home_cids and c_out not in p_list and c_out not in removed_from_patrol:
            removed_from_patrol.append(c_out)

    for c in removed_from_patrol:
        pj = patrol_out.get(c)
        if pj is None:
            continue
        md = float(pj.get("minutes_done", 0) or 0.0)
        unstarted_bulk_reset = (
            md <= 0.0
            and c not in explicit_hall_cids
            and (
                (patrol_cids is None and escort_cids is None and int(patrol or 0) == 0 and int(escort or 0) == 0)
                or (c in e_list)
            )
        )
        if unstarted_bulk_reset:
            knights.cancel_unstarted_patrol(conn, c)
            rec_list = [x for x in rec_list if x != c]
        else:
            knights.recall_patrol(conn, c, state=state, title_id=top_tid)
            if c not in rec_list:
                rec_list.append(c)
            if c not in p_list:
                p_list.append(c)

    m["patrol_cids"] = p_list
    m["escort_cids"] = e_list
    if rec_list:
        m["recalled_cids"] = rec_list
    else:
        m.pop("recalled_cids", None)
    m["patrol"], m["escort"] = len(p_list), len(e_list)
    knights.sync(conn, state, top_tid)
    fe._save_state(conn, state)
    return {
        "ok": True,
        "patrol": int(m["patrol"]),
        "escort": int(m["escort"]),
        "patrol_cids": list(m["patrol_cids"]),
        "escort_cids": list(m["escort_cids"]),
        "recalled_cids": list(m.get("recalled_cids") or []),
        "in_hall": int(m.get("hall", avail_n - int(m["patrol"]) - int(m["escort"]))),
    }


# ---------------------------------------------------------------------------
# The monthly step — charges, flags, consequences
# ---------------------------------------------------------------------------

def _marshal_wage_skim(conn, state, title, bill_d, ctx):
    """Dishonest/Greedy Marshal pockets 8-15% of monthly retinue/garrison wages with a cover alibi."""
    tid, holder = title.get("id") or "", title.get("holder") or title.get("holder_cid") or ""
    if conn is None or int(bill_d or 0) <= 0 or not (tid and holder): return None
    from db import finance_audit as fa, officer_missions as om
    mcid = om.seat_holder(conn, holder, "marshal")
    h01 = (ctx or {}).get("h01") or _h01
    if not mcid or mcid == holder or fa.marshal_honest_of(conn, state, tid, mcid, h01, lord_cid=holder):
        return None
    d_ord = int((ctx or {}).get("day_ord") or _today_ord(conn) or 0)
    if title.get("is_player") and fa.in_quiet_week(d_ord) and fa.quiet_seat(conn, d_ord)[0] == tid:
        return None
    mkey = str((ctx or {}).get("month_key") or f"{int((ctx or {}).get('year') or 1066):04d}-{int((ctx or {}).get('month') or 1):02d}")
    skim_d = max(1, int(int(bill_d) * (MARSHAL_SKIM_MIN + MARSHAL_SKIM_SPAN * h01(f"marskim|{tid}|{mkey}"))))
    alibi_k, alibi_t = fa.pick_alibi("marshal", tid, mkey, kind="wage_skim", h01=h01)
    return {"cid": mcid, "pence": skim_d, "month_key": mkey, "alibi": alibi_k, "alibi_text": alibi_t,
            "real_d": int(bill_d), "reported_d": int(bill_d) + skim_d, "kind": "wage_skim",
            "office": "marshal", "label": _MARSHAL_ALIBI_LABELS.get(alibi_k, "Garrison upkeep")}


def _roster_payees(conn, active_ros):
    """Per-knight monthly lance wage map `{cid: lance_wage}` for `active_ros`."""
    from db import knights
    return {k["cid"]: int(knights.lance_wage(conn, k["cid"])) for k in active_ros}


def month_step(conn, state, title, ctx):
    """The retinue's month. Charges are what the month in force WANTS (the
    orchestrator clamps them down the waterfall); the larder draw and the
    FACTS line ride as flags; the wage cap and the arrears consequence move
    the player's knight roster in `month_step` (never `promote`) and say so in
    tidings. `arrears` is read as the previous account left it."""
    tid = title["id"]
    tier = title.get("tier") or "Count"
    m = military_of(state, tid, tier)
    active_ros = []
    audit_note = None
    lance_men_add = 0
    lance_larder_save = 0
    holder = ""
    if conn is not None:
        from db import knights
        holder = (title.get("holder") or title.get("holder_cid")
                  or knights.player_id(conn) or "")
    if conn is not None and title.get("is_player", True):
        from db import knights
        knights.migrate_player(conn, state, tid)
        knights.sync(conn, state, tid)
        m = military_of(state, tid, tier)
        audit_note = m.pop("audit_note", None)
        ros = knights.roster(conn, tid, state=state)
        active_ros = [k for k in ros if k["duty"] != "captive"]
        m["retinue"] = len(active_ros)
        adders = _seat_military_adders(conn, tid)
        lance_men_add = int(adders.get("lance_men_add") or 0)
        lance_larder_save = int(adders.get("lance_larder_save") or 0)

    ret = int(m["retinue"])
    lines, tidings, facts = [], [], []
    charge = 0
    larder_days = 0
    arrears = int((state.get("arrears") or {}).get(tid, 0))
    opinion_nudges = []

    if arrears >= ARREARS_SULLEN and ret > 0:
        facts.append(SULLEN_LINE)
        if conn is not None and active_ros:
            from db import finance_engine as fe
            for k in active_ros:
                opinion_nudges.append((k["cid"], ARREARS_SULLEN_OPINION))
                if holder:
                    fe._bump_opinion(conn, k["cid"], holder, ARREARS_SULLEN_OPINION)

    if arrears >= ARREARS_DESERT and ret > 0:
        if conn is not None:
            from db import knights
            mkey_arr = str((ctx or {}).get("day_ord") or (ctx or {}).get("month_key") or arrears)
            elig = [
                k for k in active_ros
                if k.get("duty") not in ("riding", "captive", "with_lord")
            ]
            left_any = False
            for k in elig:
                if knights.should_leave_unpaid(
                    conn, holder, k["cid"],
                    arrears_months=arrears,
                    month_key=mkey_arr,
                ):
                    if knights.leave_unpaid(
                        conn, tid, cid=k["cid"], state=state,
                        day_ord=(ctx or {}).get("day_ord"),
                    ):
                        left_any = True
                        # Nobody vanishes (M1b): the deserter is a seeker (the knights'
                        # leave_unpaid already recorded the 'left_unpaid' deed).
                        from db import seekers as _sk
                        _sk.leave_service(conn, state, k["cid"], holder, "deserted",
                                          int((ctx or {}).get("day_ord") or (ctx or {}).get("today_ord") or 0))
                        pron = "her" if str(k.get("gender") or "") == "Female" else "his"
                        tidings.append(f"{k['name']} has left the hall for want of {pron} wages")
            if left_any and "retinue_next" in m and int(m["retinue_next"]) >= int(m["retinue"]):
                m.pop("retinue_next", None)
        else:
            m["retinue"] = ret - 1
            if "retinue_next" in m and int(m["retinue_next"]) >= m["retinue"]:
                m.pop("retinue_next")
            _trim_away(m)
            tidings.append("a household knight has left the hall unpaid")

    if conn is not None and title.get("is_player", True):
        from db import knights
        active_ros = [
            k for k in knights.roster(conn, tid, state=state)
            if k.get("duty") != "captive"
        ]
        m["retinue"] = len(active_ros)
        for k in active_ros:
            k_cid = k["cid"]
            cur_men = knights.lance_men(conn, k_cid)
            target_men = knights._initial_lance_men(k_cid) + int(lance_men_add)
            if cur_men > target_men:
                knights.set_lance_men(conn, k_cid, target_men, why="barracks_damaged")

    # The steward's envelope: for a live roster, excess knights are paid off here
    # in month_step (where conn is), never in promote, until the sum of their
    # lance wages fits the wage cap (no deed, no stain).
    cap = int(((state.get("policy") or {}).get(tid) or {}).get("wage_cap") or 0)
    if cap > 0:
        if conn is not None:
            from db import knights
            paid_off = []
            while True:
                cur_ros = [
                    k for k in knights.roster(conn, tid, state=state)
                    if k.get("duty") != "captive"
                ]
                cur_wages = sum(knights.lance_wage(conn, k["cid"]) for k in cur_ros)
                if cur_wages <= cap:
                    break
                victim = knights.least_regarded_knight(
                    conn, tid, state=state, hall_only=False
                )
                if not victim:
                    break
                knights.pay_off(
                    conn, tid, cid=victim["cid"], state=state,
                    day_ord=(ctx or {}).get("day_ord"),
                )
                paid_off.append(victim["name"])
            if paid_off:
                if "gold" in title:
                    from db import purse
                    title["gold"] = purse.balance(conn, (purse.TITLE, tid))
                m.pop("retinue_next", None)
                n_gone = len(paid_off)
                tidings.append(
                    f"the steward has paid off {n_gone} household "
                    f"{_plural(n_gone, 'knight', 'knights')}: {', '.join(paid_off)}"
                )
        else:
            pending = int(m.get("retinue_next", m["retinue"]))
            if pending * RETINUE_WAGE > cap:
                keep = cap // RETINUE_WAGE
                gone = pending - keep
                m["retinue_next"] = keep
                tidings.append(f"the steward has paid off {gone} household "
                               f"{_plural(gone, 'knight', 'knights')}")

    if conn is not None and title.get("is_player", True):
        from db import knights
        active_ros = [
            k for k in knights.roster(conn, tid, state=state)
            if k.get("duty") != "captive"
        ]
        m["retinue"] = len(active_ros)
        if active_ros and arrears == 0:
            man_wage = int(fm.WAGE_BY_ROLE["guard"])
            cur_wages = sum(knights.lance_wage(conn, k["cid"]) for k in active_ros)
            for k in active_ros:
                k_cid = k["cid"]
                cur_men = knights.lance_men(conn, k_cid)
                target_men = knights._initial_lance_men(k_cid) + int(lance_men_add)
                if cur_men > target_men:
                    knights.set_lance_men(conn, k_cid, target_men, why="barracks_damaged")
                    cur_wages -= (cur_men - target_men) * man_wage
                elif cur_men < target_men:
                    if cap <= 0 or (cur_wages + man_wage <= cap):
                        knights.set_lance_men(conn, k_cid, cur_men + 1, why="monthly_topup")
                        cur_wages += man_wage

    ret = int(m["retinue"])
    if arrears == 0 and ret > 0 and conn is not None and holder:
        from db import knights
        knights.note_paymaster_month_paid(conn, holder, state=state)

    if ret > 0:
        if conn is not None and active_ros and len(active_ros) == ret:
            from db import knights
            payees = _roster_payees(conn, active_ros)
            wages = sum(payees.values())
            for k in active_ros:
                men = knights.lance_men(conn, k["cid"])
                larder_days += max(
                    0,
                    (1 + men) * LARDER_DAYS_PER_MAN - lance_larder_save * men,
                )
        else:
            payees = None
            wages = ret * RETINUE_WAGE
            larder_days = ret * LARDER_DAYS_PER_MAN
        # `payees` names who the pay reaches (db/wages_pay.py): each living knight on the roster,
        # his lance_wage apiece - the pay IS his, so it is paid to him, never burned (scarcity v2.15 A, K1b)
        rline = {"label": f"The knights' wages — {ret} "
                          f"{_plural(ret, 'knight', 'knights')}",
                 "amount": -wages, "step": "retinue"}
        if payees is not None:
            rline["payees"] = payees
        lines.append(rline)
        charge += wages
        drill = DRILL_COST_M.get(m["drill"], 0)
        if drill:
            # the yard's masters, targets and blades are bought of the seat county's folk
            lines.append({"label": "The men drilled "
                                   + ("hard" if m["drill"] == "hard" else "in the yard"),
                          "amount": -drill, "step": "drill", "folk": True})
            charge += drill

    comps = [c for c in m.get("companies") or [] if c.get("kind") in COMPANY_KINDS]
    if comps:
        cw = 0
        for c in comps:
            hs = _company_has_stables(conn, tid, c) if conn is not None else None
            if conn is not None and c.get("kind") == "horse":
                c["has_stables"] = bool(hs)
            cw += company_wage(c, hs)
        lines.append({"label": f"{COMPANY_LABEL} — {len(comps)} "
                               f"{_plural(len(comps), 'company', 'companies')}, "
                               f"{company_men(state, tid)} men",
                      "amount": -cw, "step": "retinue", "folk": True})   # hired swords spend at the county's market
        charge += cw
        step_company_readiness(m)
        if conn is not None:
            d_ord = (ctx or {}).get("day_ord") or _today_ord(conn)
            for c in comps:
                if len(c.get("member_cids") or ()) < int(c.get("size", 0)):
                    _trickle_company_members(conn, state, c, d_ord, is_player=bool(title.get("is_player", True)))

    if tier in ("Duke", "King", "Emperor"):
        from db import manpower as _mp
        tr_banners = _mp.tier_retinue_banners(
            conn, tid, tier, fin_state=state, holder_id=holder or None)
        if tr_banners > 0:
            tr_cost = int(tr_banners) * TIER_RETINUE_WAGE_PER_BANNER
            lines.append({"step": "retinue", "label": "Standing retinue",
                          "amount": -tr_cost, "folk": True})
            charge += tr_cost

    if conn is not None and title.get("is_player", True):
        from db import knights
        knights.knights_growth_month(
            conn, tid, state,
            (ctx or {}).get("day_ord") or (ctx or {}).get("month_key"),
        )

    wage_base = max(0, charge - (DRILL_COST_M.get(m["drill"], 0) if ret > 0 else 0))
    mskim = _marshal_wage_skim(conn, state, title, wage_base, ctx)
    if mskim:
        lines.append({"label": mskim["label"], "amount": -int(mskim["pence"]),
                      "step": "retinue", "marshal_skim": mskim})
        charge += int(mskim["pence"])

    flags = {"facts": facts}
    if ret > 0:
        flags["larder_days"] = larder_days
    if mskim:
        flags["marshal_skim"] = mskim
    if opinion_nudges:
        flags["opinion_nudges"] = opinion_nudges
    if audit_note:
        flags["audit_note"] = audit_note
    return {"lines": lines, "gold_delta": -charge, "stmts": [], "flags": flags,
            "tidings": tidings}


# ---------------------------------------------------------------------------
# Readers — pure, for the war engine and the FACTS block. An untracked title
# (an NPC realm with no book) reads as neutral: zero bonus, zero away.
# ---------------------------------------------------------------------------

def _book(state, title_id):
    m = (state.get("military") or {}).get(title_id)
    return m if isinstance(m, dict) else None


def _is_npc_walls_book(state, title_id, m):
    """True when `m` was minted only by `finance_works.built_side_effects` for
    an NPC wall completion (`retinue == 0`, `walls > 0`, and never migrated or
    synced as a player roster). A ruler's host (war-ambition P2: the NPC's drill
    and companies, ruler_ai._npc_host) marks its book `npc_book` and counts the
    same, with or without walls: it is no sworn retinue, so the muster keeps its
    own cap and no hall garrison is read from it."""
    if int(m.get("retinue", 0)) != 0:
        return False
    if "patrol_cids" in m or "escort_cids" in m or "hall" in m:
        return False
    mig = state.get("knights_migrated") if isinstance(state, dict) else None
    if isinstance(mig, dict) and mig.get(title_id):
        return False
    return int(m.get("walls", 0)) > 0 or bool(m.get("npc_book"))


def drill_edge(state, title_id):
    m = _book(state, title_id)
    return DRILL_EDGE.get(m.get("drill"), 0.0) if m else 0.0


def garrison_bonus(state, title_id, conn=None):
    """+25 per typical lance (`GARRISON_PER_MAN * lance_strength / 7.0`) on duty
    'hall'. A knight on patrol, escort, riding, with_lord, or captive defends
    nothing. Falls back to the cached integer path when `conn is None`."""
    if conn is not None:
        try:
            from db import knights
            if knights.is_player_title(conn, title_id):
                # The roster lives on the TOP title; a Duke's seat county
                # shares that seat's hall, so it reads the same roster.
                top_tid = knights.top_title_of(conn) or title_id
                if top_tid != title_id and (knights.seat_fort_of(conn, title_id)
                                            != knights.seat_fort_of(conn, top_tid)):
                    return 0
                ros = knights.roster(conn, top_tid, state=state)
                hall_cids = [k["cid"] for k in ros if k["duty"] == "hall"]
                if not hall_cids:
                    return 0
                strengths = knights.lance_strength_many(conn, hall_cids)
                total = sum(
                    GARRISON_PER_MAN * float(strengths.get(cid, 0.0)) / 7.0
                    for cid in hall_cids
                )
                return int(round(total))
        except Exception:
            pass
    m = _book(state, title_id)
    if not m:
        return 0
    if "hall" in m:
        return GARRISON_PER_MAN * max(0, int(m["hall"]))
    hall = max(0, int(m.get("retinue", 0)) - men_away(state, title_id))
    return GARRISON_PER_MAN * hall


def supply_bonus(state, title_id):
    m = _book(state, title_id)
    return SUPPLY_PER_WALL * int(m.get("walls", 0)) if m else 0


def walls_bonus(state, title_id):
    m = _book(state, title_id)
    return WALLS_PER_LEVEL * int(m.get("walls", 0)) if m else 0.0


def knight_cap(state, title_id, default=None):
    """Most household knights a muster may pull from this title: the retinue.
    A title with no book — or an NPC book minted only from walls (`retinue 0`)
    — keeps the caller's own cap (`default`)."""
    m = _book(state, title_id)
    if not m or _is_npc_walls_book(state, title_id, m):
        return default
    return int(m.get("retinue", 0))


def men_away(state, title_id):
    """Sworn men out of the hall (patrol + escort) — not at a muster, so
    `_levy_for` subtracts them from the knights it may pull."""
    m = _book(state, title_id)
    return int(m.get("patrol", 0)) + int(m.get("escort", 0)) if m else 0


def _companies(state, title_id):
    m = _book(state, title_id)
    return [c for c in (m.get("companies") if m else None) or []
            if isinstance(c, dict)]


def company_men(state, title_id):
    """Men in the title's companies (sum of sizes)."""
    return sum(int(c.get("size", 0)) for c in _companies(state, title_id))


def company_banners(state, title_id):
    """A company counts its size as banners (the war engine's muster join)."""
    return company_men(state, title_id)


def _h01(key): return (zlib.crc32(str(key).encode("utf-8")) % 100_000) / 100_000.0

def step_company_readiness(m):
    if not isinstance(m, dict): return
    drill = str(m.get("drill") or "none").lower()
    delta = float(DRILL_READINESS_DELTA.get(drill, -0.10))
    for c in m.get("companies") or ():
        if isinstance(c, dict) and c.get("kind") in COMPANY_KINDS:
            r = float(c.get("readiness", DEFAULT_READINESS))
            r = (max(DEFAULT_READINESS, r + delta) if r > DEFAULT_READINESS else max(0.0, r)) if drill == "none" else max(0.0, min(1.0, r + delta))
            c["readiness"], c["drill"] = round(r, 4), drill

def company_edge(state, title_id):
    d = drill_edge(state, title_id)
    return round(sum(float(COMPANY_KINDS[c["kind"]]["edge"]) * (0.5 + d)
                     * (1.0 + (max(0.0, min(1.0, float(c.get("readiness", DEFAULT_READINESS)))) - DEFAULT_READINESS) * 0.5)
                     for c in _companies(state, title_id) if c.get("kind") in COMPANY_KINDS), 4)

def _bound_company_cids(state):
    return {str(x) for rec in ((state or {}).get("military") or {}).values() if isinstance(rec, dict)
            for c in (rec.get("companies") or ()) if isinstance(c, dict) for x in (c.get("member_cids") or ()) if x}

def _is_county_unpacked(conn, county_id):
    if conn is None or not county_id: return False
    p = {"c": str(county_id)}
    return any(_one(conn, q, p) for q in (
        "MATCH (c:LocationNode {id: $c})-[:CONTAINS]->(s:LocationNode)-[:CONTAINS]->(b:LocationNode) WHERE s.type IN ['Settlement', 'Village'] AND b.type = 'Structure' RETURN b.id ORDER BY b.id LIMIT 1",
        "MATCH (c:LocationNode {id: $c})-[:CONTAINS]->(p:LocationNode)<-[:LOCATED_IN]-(ch:Character) WHERE p.type <> 'Fortification' AND coalesce(ch.is_dead, false) = false RETURN ch.id ORDER BY ch.id LIMIT 1",
        "MATCH (c:LocationNode {id: $c})<-[:LOCATED_IN]-(ch:Character) WHERE coalesce(ch.is_dead, false) = false RETURN ch.id ORDER BY ch.id LIMIT 1"))

def _county_adult_pool(conn, county_id, exclude_cids, day_ord, limit, *, unattached_only=False):
    if conn is None or not county_id or limit <= 0: return []
    from db import ages, outfit_store, schedule_model as sm, workplace
    skip = _COMPANY_SKIP_ROLES | {str(r).lower() for r in sm.CLERGY_ROLES}
    co_col = "coalesce(ch.council_of, '')" if outfit_store.has_column(conn, "Character", "council_of") else "''"
    today = datetime.date.fromordinal(max(1, int(day_ord or _today_ord(conn) or 389300)))
    found = set()
    for pat in ("(c:LocationNode {id: $c})<-[:LOCATED_IN]-(ch:Character) WHERE true",
                "(c:LocationNode {id: $c})-[:CONTAINS]->(p:LocationNode)<-[:LOCATED_IN]-(ch:Character) WHERE p.type <> 'Fortification'",
                "(c:LocationNode {id: $c})-[:CONTAINS]->(p:LocationNode)-[:CONTAINS]->(:LocationNode)<-[:LOCATED_IN]-(ch:Character) WHERE p.type <> 'Fortification'",
                "(c:LocationNode {id: $c})-[:CONTAINS]->(p:LocationNode)-[:CONTAINS]->(:LocationNode)-[:CONTAINS]->(:LocationNode)<-[:LOCATED_IN]-(ch:Character) WHERE p.type <> 'Fortification'"):
        q = f"MATCH {pat} AND coalesce(ch.is_dead, false) = false AND coalesce(ch.is_noble, false) = false RETURN ch.id, ch.roles, ch.dob, {co_col} ORDER BY ch.id"
        for cid, roles, dob, council_of in _rows(conn, q, {"c": str(county_id)}):
            cs = str(cid)
            if cs in found or cs in exclude_cids or council_of or ({str(r).strip().lower() for r in (roles or ()) if r} & skip): continue
            if dob is not None:
                d0 = dob.date() if hasattr(dob, "date") else dob
                if ages.is_minor(today.year - d0.year - ((today.month, today.day) < (d0.month, d0.day))): continue
            found.add(cs)
    cands = sorted(found)
    if unattached_only and cands:
        wp = workplace.bulk_workplaces(conn, cands); cands = [c for c in cands if c not in wp]
    return cands[:int(limit)]

def _recruit_company_souls(conn, state, county_id, want, day_ord, trickle_cap=_COMPANY_TRICKLE_HIRE):
    if conn is None or not county_id or want <= 0: return []
    exclude = _bound_company_cids(state)
    try: exclude.update(str(r[0]) for r in _rows(conn, "MATCH (c:Character)-[:PRISONER_OF]->(:TitleNode) RETURN DISTINCT c.id"))
    except Exception: pass
    picked = _county_adult_pool(conn, county_id, exclude, day_ord, want)
    if len(picked) < want and trickle_cap > 0:
        need = min(want - len(picked), int(trickle_cap))
        for (adj,) in _rows(conn, "MATCH (c:LocationNode {id: $c})-[:BORDERS]-(a:LocationNode) WHERE a.type = 'County' AND a.id <> $c RETURN DISTINCT a.id ORDER BY a.id", {"c": str(county_id)}):
            if need <= 0: break
            if _is_county_unpacked(conn, adj):
                extra = _county_adult_pool(conn, adj, exclude | set(picked), day_ord, need, unattached_only=True)
                picked.extend(extra); need -= len(extra)
    return picked

def _bind_company_members(conn, cids, wp_target, kind):
    from db import workplace
    workplace.ensure_schema(conn)
    prior_wp = workplace.bulk_workplaces(conn, cids)
    for cid in cids:
        if wp_target: workplace.set_workplace(conn, cid, str(wp_target), role=f"company:{kind}")
    return {cid: str(prior_wp.get(cid) or "") for cid in cids}

def _release_company_members(conn, c):
    members = [str(x) for x in (c.get("member_cids") or ()) if x]
    pw = c.get("prior_works") if isinstance(c.get("prior_works"), dict) else {}
    if conn is not None and members:
        from db import workplace
        alive = {str(r[0]) for r in _rows(conn, "MATCH (c:Character) WHERE c.id IN $ids AND coalesce(c.is_dead, false) = false RETURN c.id", {"ids": members})}
        for cid in members:
            prev = str(pw.get(cid) or "")
            if cid in alive and prev and _one(conn, "MATCH (l:LocationNode {id: $l}) RETURN l.id", {"l": prev}): workplace.set_workplace(conn, cid, prev)
            else: workplace.clear_workplace(conn, cid)
    c["member_cids"], c["prior_works"] = [], {}
    return len(members)

def _trickle_company_members(conn, state, c, day_ord, *, is_player=False):
    hloc = c.get("home_loc") or ""
    crow = _one(conn, "MATCH (ct:LocationNode {type: 'County'})-[:CONTAINS]->(l:LocationNode {id: $l}) RETURN ct.id ORDER BY ct.id LIMIT 1", {"l": hloc}) if hloc else None
    cid_county, short = (str(crow[0]) if crow else ""), max(0, int(c.get("size", 0)) - len(c.get("member_cids") or ()))
    if not cid_county or short <= 0 or not (is_player or _is_county_unpacked(conn, cid_county)): return 0
    add = _recruit_company_souls(conn, state, cid_county, min(short, _COMPANY_TRICKLE_MONTH), day_ord, trickle_cap=_COMPANY_TRICKLE_MONTH)
    if not add: return 0
    pw = _bind_company_members(conn, add, hloc, c.get("kind") or "spears")
    c.setdefault("member_cids", []).extend(add); c.setdefault("prior_works", {}).update(pw)
    return len(add)

def apply_company_losses(state, title_id, frac, conn=None, day_ord=None):
    m = _book(state, title_id)
    if not m: return []
    frac, keep, lines = max(0.0, min(1.0, float(frac))), [], []
    for c in m.get("companies") or []:
        if not isinstance(c, dict): continue
        old_sz = int(c.get("size", 0))
        lost = int(old_sz * frac + 0.5)
        c["size"] = max(0, old_sz - lost)
        members = [str(x) for x in (c.get("member_cids") or ()) if x]
        if conn is not None and members and lost > 0 and old_sz > 0:
            alive = {str(r[0]) for r in _rows(conn, "MATCH (ch:Character) WHERE ch.id IN $ids AND coalesce(ch.is_dead, false) = false RETURN ch.id", {"ids": members})}
            members = [cid for cid in members if cid in alive]
            try: captives = {str(r[0]) for r in _rows(conn, "MATCH (ch:Character)-[:PRISONER_OF]->(:TitleNode) WHERE ch.id IN $ids RETURN DISTINCT ch.id", {"ids": members})}
            except Exception: captives = set()
            protected = ({str(r[0]) for r in _rows(conn, "MATCH (ch:Character) WHERE ch.id IN $ids AND (coalesce(ch.is_noble, false) = true OR 'Player' IN ch.roles) RETURN ch.id", {"ids": members})} | captives) if members else set()
            killable = [cid for cid in members if cid not in protected]
            n_kill = min(len(killable), int(len(members) * (lost / float(old_sz)) + 0.5))
            if n_kill > 0:
                from db import death_engine as _de
                ordered = sorted(killable, key=lambda cid: (_h01(f"co_loss|{c.get('id', '')}|{day_ord or 0}|{cid}"), cid))
                fallen, at_min = set(ordered[:n_kill]), (int(day_ord) * 1440 + 720 if day_ord else None)
                for fcid in ordered[:n_kill]:
                    try: _de.kill(conn, fcid, cause="killed in battle", at_minute=at_min)
                    except Exception as exc: print(f"[military] company casualty kill skipped for {fcid}: {exc}")
                members = [cid for cid in members if cid not in fallen]
                if isinstance(c.get("prior_works"), dict):
                    for fcid in fallen: c["prior_works"].pop(fcid, None)
            c["member_cids"] = members
        if c["size"] * 2 < int(c.get("size_full", c["size"])) or c["size"] <= 0:
            if conn is not None and c.get("member_cids"): _release_company_members(conn, c)
            lines.append(f"{c.get('name', 'a company')} is broken and disbanded")
        else: keep.append(c)
    if "companies" in m: m["companies"] = keep
    return lines


def _homes_of(conn, title_id, county_id=None):
    """The counties whose works a title's companies stand on: its own capital counties, plus
    (town muster, towns-m2m6 F1) the county of the yard a held Count's lord raises in, so a
    duke's or king's yard company is hired onto the ONE title the Military book and the war
    engine read (his war title) and still counts that county's works for its slots."""
    from db import finance_works as fw
    out = list(fw._county_ids_of(conn, title_id))
    if county_id and county_id not in out:
        out.append(county_id)
    return out


def company_slots_free(conn, title_id, state, county_id=None):
    """(slots from the title's county works, free slots)."""
    from db import finance_works as fw
    total = 0
    for cid in _homes_of(conn, title_id, county_id):
        total += fw.military_adders(fw._county_blob(conn, cid))["company_slots"]
    return total, total - len(_companies(state, title_id))


def _home_ok(conn, county_id, loc_id, kind):
    """The home place sits in the county, fits a built (standing) work the
    kind needs. Returns (ok, name)."""
    from db import finance_works as fw
    row = _one(conn, "MATCH (c:LocationNode {id: $c})-[:CONTAINS]->"
                     "(l:LocationNode {id: $l}) RETURN l.type, l.name",
               {"c": county_id, "l": loc_id})
    if not row:
        return False, ""
    built = fw.works_of(fw._county_blob(conn, county_id))["built"]
    for key in COMPANY_KINDS[kind]["needs_work"]:
        b = built.get(key)
        if isinstance(b, dict) and int(b.get("condition", 100)) > 0 \
                and row[0] in _WORK_SITE_TYPES.get(key, ()):
            return True, row[1] or loc_id
    return False, row[1] or loc_id


def _econ_for_arms(conn):
    """(econ state, owned): the live in-memory state when a sweep stashed one, else a fresh
    load (owned=True, so the caller saves it). (None, False) when the economy is unavailable."""
    d = getattr(conn, "__dict__", None)
    live = d.get("_sov_econ_live") if isinstance(d, dict) else None
    if isinstance(live, dict):
        return live, False
    try:
        from db import econ
        return econ.load(conn), True
    except Exception:
        return None, False


def hire_company(conn, pid, title_id, kind, home_loc_id, day_ord, county_id=None):
    """Raise a company of `kind` from a settlement of the title's county that
    has the war work. Gates: the seal is the lord's, the kind exists, a work
    the kind needs stands in the home's county, a company slot is free, the
    coffers hold a month of the wage (nothing is paid here: the wage falls on
    the next account's "Companies" line). -> {"ok", "reason", "line"}."""
    from db import finance_engine as fe
    from db import finance_works as fw
    held = _held(conn, pid, title_id)
    if not held:
        return {"ok": False, "reason": "not_yours", "line": "that seal is not yours"}
    spec = COMPANY_KINDS.get(kind)
    if not spec:
        return {"ok": False, "reason": "unknown_kind", "line": "no such company"}
    homes = _homes_of(conn, title_id, county_id)
    home_county, home_name = None, ""
    for cid in homes:
        ok, name = _home_ok(conn, cid, home_loc_id, kind)
        if ok:
            home_county, home_name = cid, name
            break
    if home_county is None:
        no_work = True
        for cid in homes:
            built = fw.works_of(fw._county_blob(conn, cid))["built"]
            if any(isinstance(built.get(k), dict)
                   and int(built[k].get("condition", 100)) > 0
                   for k in spec["needs_work"]):
                no_work = False
        return {"ok": False,
                "reason": "no_work" if no_work else "bad_home",
                "line": ("no war work stands to raise such a company"
                         if no_work else "that place cannot raise such a company")}
    state = fe._load_state(conn)
    m = military_of(state, title_id, held[0])
    _total, free = company_slots_free(conn, title_id, state, county_id=county_id)
    if free <= 0:
        return {"ok": False, "reason": "no_slot",
                "line": "every company the works can muster is already raised"}
    # The company's arms (scarcity v2.2g + F1 armoury): check castle barn arms_crate first,
    # then home county store; under siege_cut refuse the 2x import fallback if neither holds enough.
    econ_st, econ_owned = _econ_for_arms(conn)
    c_rec = ((econ_st or {}).get("counties") or {}).get(home_county)
    fort_id = fe._county_forts(conn).get(home_county) or fe._seat_fort(conn, title_id) or ""
    barn_take, county_take, surcharge = 0.0, 0.0, 0
    if isinstance(c_rec, dict):
        from db import econ
        barn_have = econ.barn_stock(econ_st, fort_id, "arms_crate") if fort_id else 0.0
        county_have = float((c_rec.get("stock") or {}).get("arms_crate", 0.0) or 0.0)
        if barn_have >= COMPANY_ARMS_CRATES:
            barn_take = float(COMPANY_ARMS_CRATES)
        elif county_have >= COMPANY_ARMS_CRATES and not econ.is_fort_besieged(econ_st, fort_id):
            county_take = float(COMPANY_ARMS_CRATES)
        elif (barn_have + county_have >= COMPANY_ARMS_CRATES
              and not econ.is_fort_besieged(econ_st, fort_id)):
            barn_take = round(barn_have, 2)
            county_take = round(float(COMPANY_ARMS_CRATES) - barn_take, 2)
        elif econ.is_siege_cut(econ_st, home_county) or econ.is_fort_besieged(econ_st, fort_id):
            return {"ok": False, "reason": "besieged: cannot import arms",
                    "line": "besieged: cannot import arms"}
        else:
            surcharge = ARMS_IMPORT_SURCHARGE_X * ec.good_base_d("arms_crate")
    arms_take = round(barn_take + county_take, 2)
    has_stables = bool(_blob_has_work(fw._county_blob(conn, home_county), "stables")) if kind == "horse" else False
    hire_wage = company_wage({"kind": kind}, has_stables)
    if held[1] < hire_wage + surcharge:
        return {"ok": False, "reason": "short_coin",
                "line": "the coffers do not hold a month's wages for the company"
                        + (" and the cost of bringing in its arms" if surcharge else "")}
    if surcharge:
        from db import purse
        # An OUTLAND IMPORT (the arms come from abroad), one of the named exits: the coin leaves the
        # map, and the leading words of the label (balance_sim.norm_why) file it with the cogs'
        # "outland_import" in money_flows.
        paid = purse.transfer(conn, ("title", title_id), None, surcharge,
                              "Outland import: arms brought in for a new company")
        if paid < surcharge:
            return {"ok": False, "reason": "short_coin",
                    "line": "the coffers do not hold the cost of bringing in the company's arms"}
    # Lazily: a book without companies keeps its old shape (no state change).
    if not isinstance(m.get("companies"), list):
        m["companies"] = []
    m["company_seq"] = int(m.get("company_seq", 0)) + 1
    name = f"the {home_name} {spec['label']}"
    try:
        from db import knights as _kn_h
        is_player_hire = _kn_h.is_player_title(conn, title_id) or str(pid) == str(_kn_h.player_id(conn) or "")
    except Exception: is_player_hire = False
    unpacked = _is_county_unpacked(conn, home_county)
    if is_player_hire and not unpacked:
        srow = _one(conn, "MATCH (c:LocationNode {id: $c})-[:CONTAINS]->(s:LocationNode) WHERE s.type IN ['Settlement', 'Village'] AND s.x IS NOT NULL AND s.y IS NOT NULL AND (s.x <> 0.0 OR s.y <> 0.0) RETURN s.id ORDER BY s.id LIMIT 1", {"c": str(home_county)})
        if srow:
            try:
                from db import construction_jobs as _cj
                _cj._ensure_county_unpacked(conn, home_county, place_id=home_loc_id or srow[0])
                unpacked = _is_county_unpacked(conn, home_county)
            except Exception: pass
    member_cids = _recruit_company_souls(conn, state, home_county, int(spec["size"]), day_ord) if (is_player_hire or unpacked) else []
    prior_works = _bind_company_members(conn, member_cids, home_loc_id or fort_id, kind) if member_cids else {}
    c = {"id": f"co_{title_id}_{m['company_seq']}", "kind": kind, "name": name,
         "home_loc": home_loc_id, "size": int(spec["size"]), "size_full": int(spec["size"]),
         "drill": m["drill"], "hired_day": int(day_ord), "readiness": DEFAULT_READINESS,
         "has_stables": has_stables, "member_cids": member_cids, "prior_works": prior_works}
    if isinstance(c_rec, dict):
        from db import econ
        with econ.ECON_LOCK:
            est_w = econ.load(conn) if econ_owned else econ_st
            if arms_take:
                if barn_take > 0.0:
                    econ.barn_take(est_w, fort_id, "arms_crate", barn_take)
                if county_take > 0.0:
                    econ.take(est_w, home_county, "arms_crate", county_take)
            else:
                c["arms_county"] = home_county      # disband clears the county's want again
                econ.set_extra_want(est_w, home_county, f"arms:{c['id']}",
                                    {"arms_crate": COMPANY_ARMS_CRATES})
            if econ_owned:
                econ.save(conn, est_w)
    m["companies"].append(c)
    fe._save_state(conn, state)
    line = f"{name} is raised, {c['size']} strong"
    if surcharge:
        line += f"; {surcharge}d paid to bring in its arms"
    taken_out = int(round(arms_take)) if float(arms_take).is_integer() else arms_take
    return {"ok": True, "reason": "", "company": dict(c), "line": line,
            "arms": {"taken": taken_out, "import_d": surcharge}}


def disband_company(conn, pid, title_id, company_id):
    from db import finance_engine as fe
    held = _held(conn, pid, title_id)
    if not held:
        return {"ok": False, "reason": "not_yours", "line": "that seal is not yours"}
    state = fe._load_state(conn)
    m = military_of(state, title_id, held[0])
    for i, c in enumerate(m.get("companies") or []):
        if c.get("id") == company_id:
            _release_company_members(conn, c)
            m["companies"].pop(i)
            fe._save_state(conn, state)
            if c.get("arms_county"):
                econ_st, econ_owned = _econ_for_arms(conn)
                if isinstance(econ_st, dict):
                    from db import econ
                    econ.clear_extra_want(econ_st, c["arms_county"], f"arms:{company_id}")
                    if econ_owned:
                        econ.save(conn, econ_st)
            return {"ok": True, "reason": "",
                    "line": f"{c.get('name', 'the company')} is disbanded"}
    return {"ok": False, "reason": "no_such_company",
            "line": "there is no such company"}


dismiss_company = disband_company


def facts_lines(state, title_id):
    """The FACTS lines the retinue earns: sullen in arrears, away on errands."""
    m = _book(state, title_id)
    out = []
    for c in _companies(state, title_id):
        out.append(f"{c.get('name', 'a company')} "
                   f"({int(c.get('size', 0))} men) stands under the lord's pay")
    if not m or int(m.get("retinue", 0)) <= 0:
        return out
    if int((state.get("arrears") or {}).get(title_id, 0)) >= ARREARS_SULLEN:
        out.append(SULLEN_LINE)
    if men_away(state, title_id) > 0:
        out.append(AWAY_LINE)
    return out


# ---------------------------------------------------------------------------
# The Arms tab
# ---------------------------------------------------------------------------

def view(conn, state, title):
    """What the Economy book's Arms tab shows. Pence as ints; the client
    formats £sd. `bill` is what the NEXT account strikes (the values in
    force); `bill_after` is the bill once pending changes bind."""
    tid = title["id"]
    tier = title.get("tier") or "Count"
    m = military_of(state, tid, tier)
    barracks = has_barracks(conn, tid)
    ret = int(m["retinue"])
    query_tid = tid
    active_ros = None
    if conn is not None:
        try:
            from db import knights as _knights
            query_tid = tid
            if _knights.is_player_title(conn, tid):
                top_tid = _knights.top_title_of(conn)
                if top_tid:
                    query_tid = top_tid
            ros = _knights.roster(conn, query_tid, state=state)
            if ros or _knights.is_player_title(conn, query_tid):
                active_ros = [k for k in ros if k.get("duty") != "captive"]
                ret = len(active_ros)
        except Exception:
            active_ros = None
    ret_then = int(m.get("retinue_next", ret))
    drill_then = m.get("drill_next", m["drill"])
    away = men_away(state, tid)
    if active_ros is not None:
        retinue_cost = sum(_roster_payees(conn, active_ros).values())
        retinue_cost_then = retinue_cost
    else:
        retinue_cost = ret * RETINUE_WAGE
        retinue_cost_then = ret_then * RETINUE_WAGE

    def _bill(r, r_cost, d):
        return {"retinue": r_cost if r > 0 else 0,
                "drill": DRILL_COST_M[d] if r > 0 else 0}

    now = _bill(ret, retinue_cost, m["drill"])
    then = _bill(ret_then, retinue_cost_then, drill_then)
    if query_tid != tid:
        # the retinue is the top title's (knights.roster): its wages and drill are billed there once
        now, then = _bill(0, 0, m["drill"]), _bill(0, 0, drill_then)
    goals = (state.get("officer_goals") or {}).get(tid)
    if isinstance(goals, dict) and goals.get("marshal") and state.get("elbow_holds"):
        # the marshal's ask he has yet to raise in person (finance_elbow's hold)
        try:
            from db import drama_engine
            from db import finance_elbow
            if finance_elbow.withheld(state, tid, "marshal",
                                      int(drama_engine.now_abs(conn)) or None,
                                      goals.get("marshal")):
                goals = {k: v for k, v in goals.items() if k != "marshal"}
        except Exception as exc:
            print(f"[military] elbow hold read skipped: {exc}")
    from db import manpower as _mp
    tr_top = (query_tid == tid) and (conn is None or _mp._is_holder_top_title(conn, tid, tier))
    tr_max = int(_mp.TIER_RETINUE_BANNERS.get(str(tier or ""), 0)) if tr_top else 0
    tr_pct = tier_retinue_pct_of(state, tid)
    tr_pct_next = tier_retinue_pct_next_of(state, tid)
    if tr_pct_next == tr_pct:
        tr_pct_next = None
    tr_holder = title.get("holder") or None
    tr_missed = _mp.missed_wage_months(conn, tid, fin_state=state, holder_id=tr_holder) if tr_max > 0 else 0
    tr_erosion = _mp.TIER_RETINUE_EROSION[min(tr_missed, len(_mp.TIER_RETINUE_EROSION) - 1)] if tr_max > 0 else 1.0
    tr_banners = (_mp.tier_retinue_banners(
        conn, tid, tier, fin_state=state, holder_id=tr_holder, is_top=tr_top, pct=tr_pct)
        if tr_max > 0 else 0)
    tr_cost_after = (tier_retinue_cost_month(
        conn, state, tid, tier, pct=(tr_pct if tr_pct_next is None else tr_pct_next),
        holder_id=tr_holder, is_top=tr_top) if tr_max > 0 else 0)
    return {
        "title_id": tid,
        "retinue": ret, "retinue_next": m.get("retinue_next"),
        "cap": None, "base_cap": None, "barracks": barracks,
        "wage_each": RETINUE_WAGE,
        "cost_month": retinue_cost,
        "drill": m["drill"], "drill_next": m.get("drill_next"),
        "drill_levels": [{"key": k, "cost": DRILL_COST_M[k], "edge": DRILL_EDGE[k]}
                         for k in DRILL_LEVELS],
        "tier_retinue": {
            "tier": tier,
            "max_banners": tr_max,
            "banners": int(tr_banners),
            "pct": int(tr_pct),
            "pct_next": tr_pct_next,
            "wage_per_banner": TIER_RETINUE_WAGE_PER_BANNER,
            "cost_month": int(tr_banners) * TIER_RETINUE_WAGE_PER_BANNER,
            "cost_month_after": int(tr_cost_after),
            "erosion_mult": float(tr_erosion),
            "missed_months": int(tr_missed),
        },
        "walls": int(m["walls"]), "walls_max": WALLS_MAX,
        "patrol": int(m["patrol"]), "escort": int(m["escort"]),
        "in_hall": ret - away,
        "bill": dict(now, total=now["retinue"] + now["drill"]),
        "bill_after": dict(then, total=then["retinue"] + then["drill"]),
        "treasury": int(title.get("gold") or 0),
        "arrears_months": int((state.get("arrears") or {}).get(tid, 0)),
        "facts": facts_lines(state, tid),
        "companies": [dict(c, readiness=round(float(c.get("readiness", DEFAULT_READINESS)), 3),
                           bound_count=len(c.get("member_cids") or ()))
                      for c in _companies(state, tid)],
        "company_men": company_men(state, tid),
        "company_edge": company_edge(state, tid),
        "company_slots": company_slots_free(conn, tid, state)[0],
        "company_slots_free": company_slots_free(conn, tid, state)[1],
        "company_bill": sum(company_wage(c, _company_has_stables(conn, tid, c) if conn is not None else None)
                            for c in _companies(state, tid)
                            if c.get("kind") in COMPANY_KINDS),
        "company_kinds": {k: dict(v, needs_work=list(v["needs_work"]))
                          for k, v in COMPANY_KINDS.items()},
        "marshal_ask": goals.get("marshal") if isinstance(goals, dict) else None,
    }
