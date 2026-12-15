"""Off-screen court plots (Epic C, phase C4 Part 1): the realm moves behind the hills.

The rule-driven plot engine for every court the player is NOT in. A plot is
WILLED, never rolled out of thin air: a motive built from real graph facts
(rivalry, a blocked inheritance, a claim, a grievance the plotter KNOWS of, a
hostile faith, envy, a stolen seat, a steward's greed) and the plotter's
conscience and traits, then one keyed deterministic die (h01).

THE ONE STORE. A plot is a PlotNode + IN_PLOT edges (db/plots.py), its secrets
are Deeds (plot_begun / conspired / pledged) learned through KNOWS_DEED. Our
plots carry detail["c4_plot"] = True, so this engine and C2's in-keep engine
(detail["c2_plot"], LLM-decided) never drive each other's plots. We never start
or step a plot in the player's seat or the fort he stands in, and never touch a
c2 plot.

WHO PLOTS AGAINST WHOM. Mostly NPC against NPC: rivals, heirs, councillors,
spouses, a steward against his lord. The player is one possible target and only
by rule of a distant vassal in his OWN castle: undermine/dues and
undermine/slander, never anything lethal (user 11-01).

PACE IS BY THRESHOLDS, NEVER CAPS. Every knob below is a module constant that
the Part 5 balance sim can tune (MOTIVE_THRESHOLD, P_START_*, KILL_SCORE_GATE,
the leak bases, COOLDOWN_DAYS). There is no cap on plots per court, per decade
or per year; saturation is structural (one led plot per soul, every extra
mouth raises both strength and leak odds, spymasters watch their courts, a
burned plotter waits before he tries again).

SPEED OF WORD. Nothing here writes a HUD line or a journal line for a distant
stranger. The outcomes (db/court_plot_outcomes.py: resolve_strike /
resolve_exposure) go through the engines that already carry news by roads.

CATCH-UP. Each court steps on its own weekday (court_weekday), staggering the
~40 courts across the week. All dice are keyed on (plot, soul, week) and every
input is a stable column, so N one-day passes == one N-day jump (the cursor is
GameState.court_plots_day, stamped after each day replayed).

QUERIES. A day's pass is a constant number of batched reads for the ~1/7 of
courts scheduled that day (never one per soul); the poison-care check is one
flat query that returns nothing on a quiet day.
"""
from __future__ import annotations

import datetime
import json
import zlib

# --------------------------------------------------------------------------
# THE KNOBS (Part 5's balance sim tunes these; there is NO cap anywhere)
# --------------------------------------------------------------------------
CATCHUP_MAX_DAYS = 120          # never replay more than ~4 months in one pass
RIPE_WEEKS = 3                  # a plot needs three weekly steps to ripen
RIPE_MINUTES = RIPE_WEEKS * 7 * 1440
MOTIVE_THRESHOLD = 50           # Part 5 decade sim (11-01, full world sim, 100 courts): was 30 -> ~275 plots in
                                # year 1, 135 of them council/slander; 44 still climbed 67 -> 92 -> 117 a year.
ABANDON_MOTIVE_FLOOR = 15       # a plot whose motive has died is dropped
GRIEVANCE_FLOOR = 18            # the structural terms alone must reach this
ACCEPT_THRESHOLD = 28           # a recruit says yes at/above
TELL_THRESHOLD = -25            # a recruit refuses AND tells at/below
ILL_WILL_FLOOR = -25            # OPINION_OF at/below this is a real grudge (+8..+24)
COUNCIL_AMBITION_PTS = 10       # a seat-hungry courtier eyeing a councillor
KILL_SCORE_GATE = 58            # 11-01 sim: 30-40 made blood feuds run away (63 assassinations in a year);
                                # 50 still climbed 7 -> 12 -> 29 a year; 56-58 with threshold 48-50 settles
P_START_BASE = 0.03             # weekly start chance at the threshold (sim 11-01: 0.06 let a feud pool convert in weeks)
P_START_SLOPE = 0.005           # per motive point above the threshold
P_START_MAX = 0.45
STRIKE_MARGIN = 5               # strength >= watch + this -> strike
IMPATIENT_WEEKS = 6             # after this a restless leader strikes anyway
STALE_WEEKS = 26                # a plot that never found its moment dies
# A burned plotter waits before the next try (days from the old plot's last
# step). Natural, not a cap: a soul with a fresh failure is not hatching.
COOLDOWN_DAYS = {"exposed": 730, "failed": 480, "succeeded": 730, "abandoned": 140}
LEAK_BASE = {"leader": 0.030, "recruit": 0.060, "supporter": 0.070}   # per week, per mouth
LEAK_MIN, LEAK_MAX = 0.004, 0.35
SPY_FINDS_DIRECT = 0.55         # of a leak, the share the spymaster hears himself
REFUSED_MAX = 8                 # remembered refusers (so a leader never re-asks)

_TIER_RANK = {"Emperor": 4, "King": 3, "Duke": 2, "Count": 1}
_PUSH_TRAITS = {"Schemer": 16, "Ambitious": 10, "Deceitful": 10, "Murderer": 12,
                "Sadistic": 10, "Arbitrary": 6, "Callous": 6, "Wrathful": 6,
                "Paranoid": 5, "Traitor": 10}
_BRAKE_TRAITS = {"Content": 16, "Honest": 14, "Just": 12, "Compassionate": 10,
                 "Forgiving": 10, "Craven": 8, "Humble": 6}
_HEAVY_WRONGS = frozenset({"murder", "poison", "prisoner_executed", "prisoner_tortured"})
_LIGHT_WRONGS = frozenset({"assault", "prisoner_banished", "officer_dismissed",
                           "betrothal_broken", "alliance_broken", "ravage_lands",
                           "slight", "slander", "left_unpaid", "theft", "embezzlement"})
_WRONG_KINDS = sorted(_HEAVY_WRONGS | _LIGHT_WRONGS | {"refused_fealty"})
JOB_FIT_ROLES = {
    "poison": ("cook", "under_cook", "butler", "pantler", "brewer", "baker",
               "physician", "chaplain", "chambermaid", "hall_servant", "page",
               "handmaid", "lady_in_waiting"),
    "blade": ("marshal", "captain", "guard_sergeant", "household_knight",
              "guard", "huntsman", "porter"),
    "skim": ("steward", "seneschal", "chamberlain"),
    "council": ("spymaster", "chancellor", "steward", "marshal", "chaplain",
                "courtier", "lady_in_waiting"),
    "slander": ("spymaster", "chancellor", "steward", "marshal", "chaplain",
                "courtier", "lady_in_waiting"),
    "dues": ("spymaster", "chancellor", "steward", "marshal", "chaplain",
             "courtier", "lady_in_waiting"),
}
_FIT_BONUS = {"poison": 18, "blade": 16, "skim": 16, "council": 12,
              "slander": 12, "dues": 12}
_POISON_FOOD_ROLES = frozenset({"cook", "under_cook", "butler", "pantler",
                                "brewer", "baker", "physician", "chaplain"})
_REMOTE_AIMS = ("dues", "slander")   # all that can reach a target outside the court
_WRONG_HONEST = ("Honest", "Loyal", "Just")


# --------------------------------------------------------------------------
# small primitives
# --------------------------------------------------------------------------
def _rows(conn, query: str, params: dict | None = None) -> list[list]:
    res = conn.execute(query, params or {})
    out = []
    while res.has_next():
        out.append(res.get_next())
    return out


def _one(conn, query: str, params: dict | None = None):
    r = _rows(conn, query, params)
    return r[0] if r else None


def _soft(conn, query: str, params: dict | None = None) -> list[list]:
    """A read of an optional table/column: [] when the world lacks it."""
    try:
        return _rows(conn, query, params)
    except Exception as exc:
        print(f"[court_plots] optional read skipped: {str(exc)[:90]}")
        return []


def h01(key: str) -> float:
    """Deterministic 0..1 from a string key (the off_screen_engine primitive)."""
    return ((zlib.crc32(key.encode("utf-8")) & 0xFFFFFFFF) % 100_000) / 100_000.0


def court_weekday(court_id: str) -> int:
    """The one weekday this court steps on (staggers ~40 courts over the week)."""
    return int((zlib.crc32(f"cplot_wd|{court_id}".encode("utf-8")) & 0xFFFFFFFF) % 7)


def _clamp(lo, hi, v):
    return max(lo, min(hi, v))


def _fort_nodes(conn, fort_ids) -> dict[str, str]:
    """{node id: fort id} for each fort, its Structures and their Rooms. A materialised fort's people carry a
    Structure or Room id in Character.home_id, never the Fortification's (Kuzu Law 3: two explicit hops)."""
    fids = sorted({str(f) for f in fort_ids if f})
    out = {f: f for f in fids}
    if not fids:
        return out
    structs: dict[str, str] = {}
    for fid, sid in _rows(conn, "MATCH (f:LocationNode)-[:CONTAINS]->(s:LocationNode) "
                                "WHERE f.id IN $f AND s.type = 'Structure' RETURN f.id, s.id ORDER BY f.id ASC, s.id ASC",
                          {"f": fids}):
        structs.setdefault(str(sid), str(fid))
    out.update(structs)
    if structs:
        for sid, rid in _rows(conn, "MATCH (s:LocationNode)-[:CONTAINS]->(r:LocationNode) "
                                    "WHERE s.id IN $s AND r.type = 'Room' RETURN s.id, r.id ORDER BY s.id ASC, r.id ASC",
                              {"s": sorted(structs)}):
            out.setdefault(str(rid), structs[str(sid)])
    return out


def _home_to_fort(conn, homes) -> dict[str, str]:
    """{home id: its Fortification id} for the homes that resolve (a home that is already a Fortification maps to
    itself; a Structure or Room maps up). A home that resolves to no fort is left out - callers use .get(h, h)."""
    hs = sorted({str(h) for h in homes if h})
    out: dict[str, str] = {}
    if not hs:
        return out
    for (i,) in _rows(conn, "MATCH (l:LocationNode) WHERE l.id IN $h AND l.type = 'Fortification' RETURN l.id "
                            "ORDER BY l.id ASC", {"h": hs}):
        out[str(i)] = str(i)
    rest = [h for h in hs if h not in out]
    if not rest:
        return out
    up: dict[str, str] = {}
    for sid, fid in _rows(conn, "MATCH (f:LocationNode)-[:CONTAINS]->(s:LocationNode) WHERE s.id IN $h "
                                "AND f.type = 'Fortification' RETURN s.id, f.id ORDER BY s.id ASC, f.id ASC",
                          {"h": rest}):
        up.setdefault(str(sid), str(fid))
    rooms = [h for h in rest if h not in up]
    if rooms:
        rpar: dict[str, str] = {}
        for rid, sid in _rows(conn, "MATCH (s:LocationNode)-[:CONTAINS]->(r:LocationNode) WHERE r.id IN $h "
                                    "AND s.type = 'Structure' RETURN r.id, s.id ORDER BY r.id ASC, s.id ASC",
                              {"h": rooms}):
            rpar.setdefault(str(rid), str(sid))
        if rpar:
            for sid, fid in _rows(conn, "MATCH (f:LocationNode)-[:CONTAINS]->(s:LocationNode) WHERE s.id IN $h "
                                        "AND f.type = 'Fortification' RETURN s.id, f.id ORDER BY s.id ASC, f.id ASC",
                                  {"h": sorted(set(rpar.values()))}):
                for rid, psid in rpar.items():
                    if psid == str(sid):
                        up.setdefault(rid, str(fid))
    out.update(up)
    return out


def ensure_schema(conn) -> None:
    """Idempotently add the day cursor and the plot tables. Never call inside
    an open transaction (Kuzu Law 4)."""
    if conn is None or conn.__dict__.get("_sov_ddl_court_plots"):
        return
    try:
        from db import schema
        schema.ensure_migrations(conn)      # carries court_plots_day for old worlds
    except Exception as exc:
        print(f"[court_plots] migrations skipped: {exc}")
    try:
        conn.execute("ALTER TABLE GameState ADD court_plots_day INT64 DEFAULT 0")
    except Exception:
        pass                                # already there
    conn.__dict__["_sov_ddl_court_plots"] = True
    from db import plots
    plots.ensure_schema(conn)


def configure(conn) -> None:
    ensure_schema(conn)


def seed_state(conn, day_ord: int) -> None:
    """Stamp the cursor (a fresh world / a test): the next pass starts after it."""
    configure(conn)
    conn.execute("MATCH (g:GameState) SET g.court_plots_day = $d", {"d": int(day_ord)})


def is_c4_plot(plot: dict | None) -> bool:
    d = (plot or {}).get("detail_obj") or {}
    return bool(d.get("c4_plot")) and not d.get("c2_plot")


# --------------------------------------------------------------------------
# the player's forts (no rule-driven plot there) and the rulers' courts
# --------------------------------------------------------------------------
def excluded_forts(conn) -> tuple[str, set[str]]:
    """(player_id, forts where this engine never starts or steps a plot): the
    live bubble, the fort the lord stands in, and the seat of his bed. In those
    places souls decide for themselves (C2, by the LLM)."""
    row = _one(conn, "MATCH (p:Character) WHERE 'Player' IN p.roles "
                     "RETURN p.id ORDER BY p.id ASC LIMIT 1")
    player_id = str(row[0] or "") if row else ""
    ex: set[str] = set()
    try:
        from db import drama_engine
        ex.add(str(drama_engine.BUBBLE_FORT.get("id") or ""))
    except Exception:
        pass
    if player_id:
        try:
            from db import word
            ex.add(str(word.lord_place(conn, player_id) or ""))
            ex.add(str(word.seat_of(conn, player_id) or ""))
        except Exception:
            pass
    ex.discard("")
    return player_id, ex


def _world_rulers(conn) -> dict:
    """{'rulers': {cid: {...}}, 'holder': {tid: cid}, 'liege_of': {cid: cid},
    'court_ruler': {court_id: cid}}: who rules, from which fort, under whom.
    A handful of flat reads, whatever the number of courts."""
    rows = _rows(
        conn,
        "MATCH (h:Character)-[:HOLDS_TITLE]->(t:TitleNode) "
        "WHERE NOT coalesce(h.is_dead, false) "
        "OPTIONAL MATCH (t)-[:CAPITAL_LOCATION]->(cap:LocationNode) "
        "RETURN h.id, t.id, coalesce(t.tier, ''), coalesce(cap.id, ''), "
        "coalesce(h.home_id, ''), coalesce(t.gold, 0), 'Player' IN h.roles "
        "ORDER BY h.id ASC, t.id ASC")
    rulers: dict[str, dict] = {}
    holder: dict[str, str] = {}
    home_fort = _home_to_fort(conn, [r[4] for r in rows])   # a Structure/Room home -> its Fortification
    rows = [(a, b, c, d, home_fort.get(str(e or ""), str(e or "")), f, g) for a, b, c, d, e, f, g in rows]
    for cid, tid, tier, cap, home, gold, is_pl in rows:
        cid, tid = str(cid), str(tid)
        r = rulers.setdefault(cid, {"tids": [], "caps": [], "home": str(home or ""),
                                    "top_tid": "", "rank": -1, "gold": 0,
                                    "player": bool(is_pl)})
        r["tids"].append(tid)
        if cap:
            r["caps"].append(str(cap))
        holder[tid] = cid
        rk = _TIER_RANK.get(str(tier), 0)
        if rk > r["rank"]:
            r["rank"], r["top_tid"], r["gold"] = rk, tid, int(gold or 0)
    if not rulers:
        return {"rulers": {}, "holder": {}, "liege_of": {}, "court_ruler": {}}

    # a ruler's court is the fort he lives in; else a fort in his capital land
    homes = sorted({r["home"] for r in rulers.values() if r["home"]})
    forts = {str(r[0]) for r in _rows(
        conn, "MATCH (l:LocationNode) WHERE l.id IN $ids AND l.type = 'Fortification' "
              "RETURN l.id ORDER BY l.id ASC", {"ids": homes})} if homes else set()
    caps = sorted({c for r in rulers.values() for c in r["caps"]})
    cap_forts: dict[str, list[str]] = {}
    if caps:
        for q in ("MATCH (a:LocationNode)-[:CONTAINS]->(f:LocationNode) "
                  "WHERE a.id IN $caps AND f.type = 'Fortification' "
                  "RETURN a.id, f.id ORDER BY a.id ASC, f.id ASC",
                  "MATCH (a:LocationNode)-[:CONTAINS]->(:LocationNode)-[:CONTAINS]->(f:LocationNode) "
                  "WHERE a.id IN $caps AND f.type = 'Fortification' "
                  "RETURN a.id, f.id ORDER BY a.id ASC, f.id ASC"):
            for a, f in _rows(conn, q, {"caps": caps}):
                cap_forts.setdefault(str(a), []).append(str(f))
        for c in caps:
            if c in cap_forts:
                cap_forts[c] = sorted(set(cap_forts[c]))
    court_ruler: dict[str, str] = {}
    for cid in sorted(rulers):
        r = rulers[cid]
        court = r["home"] if r["home"] in forts else ""
        if not court:
            for c in r["caps"]:
                if cap_forts.get(c):
                    court = cap_forts[c][0]
                    break
        r["court_id"] = court
        if court and court not in court_ruler:
            court_ruler[court] = cid
        elif court:
            # two rulers share a fort: the higher tier keeps it as his court
            other = court_ruler[court]
            if r["rank"] > rulers[other]["rank"]:
                court_ruler[court] = cid

    # liege: the holder of the title above his top title (independence honoured)
    top_tids = sorted({r["top_tid"] for r in rulers.values() if r["top_tid"]})
    liege_of: dict[str, str] = {}
    if top_tids:
        try:
            from db import lieges
            free = lieges._free(conn, top_tids)
        except Exception:
            free = set()
        up: dict[str, str] = {}
        for a, b in _rows(conn, "MATCH (a:TitleNode)-[:DE_FACTO_VASSAL_OF]->(b:TitleNode) "
                                "WHERE a.id IN $ids RETURN a.id, b.id ORDER BY a.id ASC, b.id ASC",
                          {"ids": top_tids}):
            up.setdefault(str(a), str(b))
        for cid, r in rulers.items():
            t = r["top_tid"]
            if t in free or t not in up:
                continue
            lord = holder.get(up[t], "")
            if lord and lord != cid:
                liege_of[cid] = lord
    return {"rulers": rulers, "holder": holder, "liege_of": liege_of,
            "court_ruler": court_ruler}


# --------------------------------------------------------------------------
# the batched snapshot of today's scheduled courts
# --------------------------------------------------------------------------
class _Snap:
    """Everything the motive and the weekly step read, loaded in a constant
    number of flat queries for today's scheduled courts."""

    def __init__(self):
        self.day = 0
        self.chars: dict[str, dict] = {}
        self.imprisoned: set[str] = set()
        self.guarded: set[str] = set()
        self.courts: dict[str, dict] = {}
        self.rival: set[tuple[str, str]] = set()
        self.friend: set[tuple[str, str]] = set()
        self.lover: set[tuple[str, str]] = set()
        self.parent_of: set[tuple[str, str]] = set()
        self.spouse: set[tuple[str, str]] = set()
        self.heir: dict[str, dict[str, int]] = {}
        self.claim: dict[str, set[str]] = {}
        self.secret_claim: dict[str, set[tuple[str, str]]] = {}
        self.wrongs: dict[str, list[tuple[str, str, str]]] = {}
        self.reproach: set[tuple[str, str]] = set()
        self.ill: dict[tuple[str, str], int] = {}
        self.faith: dict[str, str] = {}
        self.secret_faith: dict[str, str] = {}
        self.state_faith: dict[str, str] = {}
        self.skills: dict[str, dict] = {}
        self.titles_of: dict[str, list[str]] = {}
        self.top_of: dict[str, str] = {}     # ruler -> his TOP title (finance keys pressure on it)
        self.fin: dict = {}
        self.abroad: set[str] = set()

    def trait(self, cid: str, name: str) -> bool:
        return name in (self.chars.get(cid) or {}).get("traits", ())

    def skill(self, cid: str, name: str, default: int = 8) -> int:
        v = (self.skills.get(cid) or {}).get(name)
        return int(v) if isinstance(v, (int, float)) and v >= 0 else default

    def kin(self, a: str, b: str) -> bool:
        """Close kin: parent, child, sibling or spouse."""
        if (a, b) in self.parent_of or (b, a) in self.parent_of or (a, b) in self.spouse:
            return True
        pa = {p for (p, c) in self.parent_of if c == a}
        return bool(pa) and any((p, b) in self.parent_of for p in pa)

    def close_kin_of(self, a: str) -> set[str]:
        out = {b for (x, b) in self.parent_of if x == a}
        out |= {x for (x, b) in self.parent_of if b == a}
        out |= {b for (x, b) in self.spouse if x == a}
        for p in {x for (x, b) in self.parent_of if b == a}:
            out |= {b for (x, b) in self.parent_of if x == p}
        out.discard(a)
        return out


def _age(dob, day_ord: int) -> int:
    try:
        return int((datetime.date.fromordinal(int(day_ord)) - dob).days // 365.25)
    except Exception:
        return 30


def _load_snap(conn, world: dict, courts: dict, day_ord: int, plots_today: list,
               members_by_pid: dict, fin_state: dict) -> _Snap:
    """courts: {court_id: {'ruler': cid, ...}}. One batched read per relation."""
    from db import ages, household_generator, skills as _skills
    s = _Snap()
    s.day = int(day_ord)
    s.fin = fin_state
    rulers = world["rulers"]
    ruler_cids = sorted({c["ruler"] for c in courts.values() if c["ruler"]})
    fids = sorted(courts)
    node_fort = _fort_nodes(conn, fids)      # home_id may be a Structure/Room of a materialised fort
    tids = sorted({t for rc in ruler_cids for t in (rulers.get(rc) or {}).get("tids", [])})
    for rc in ruler_cids:
        s.titles_of[rc] = list((rulers.get(rc) or {}).get("tids", []))
        s.top_of[rc] = str((rulers.get(rc) or {}).get("top_tid") or "")

    heirs_extra: set[str] = set()
    if tids:
        for cid, tid, ln in _rows(
                conn, "MATCH (c:Character)-[r:HEIR_TO]->(t:TitleNode) WHERE t.id IN $tids "
                      "RETURN c.id, t.id, coalesce(r.line_of_succession, 99) AS ln "
                      "ORDER BY t.id ASC, ln ASC, c.id ASC", {"tids": tids}):
            s.heir.setdefault(str(cid), {})[str(tid)] = int(ln)
            heirs_extra.add(str(cid))
        for cid, tid in _rows(
                conn, "MATCH (c:Character)-[cl:CLAIM_ON]->(t:TitleNode) WHERE t.id IN $tids "
                      "AND (coalesce(cl.expires_day, 0) = 0 OR cl.expires_day >= $d) "
                      "RETURN c.id, t.id ORDER BY c.id ASC, t.id ASC",
                {"tids": tids, "d": int(day_ord)}):
            s.claim.setdefault(str(cid), set()).add(str(tid))
            heirs_extra.add(str(cid))

    house_fort: dict[str, str] = {}
    try:
        from db import dungeon as _dg_cp
        for fid in sorted(courts):
            for hc in (_dg_cp.house_arrest_cids(conn, fid) or ()):
                house_fort[str(hc)] = fid
    except Exception:
        pass
    extra: set[str] = set(ruler_cids) | heirs_extra | set(house_fort)
    for c in courts.values():
        if c.get("liege"):
            extra.add(c["liege"])
    for p in plots_today:
        extra.add(p["leader_id"])
        extra.add(p["target_id"])
        for m in members_by_pid.get(p["id"], ()):
            extra.add(m["cid"])
    extra.discard("")

    rows = _rows(
        conn,
        "MATCH (c:Character) WHERE NOT coalesce(c.is_dead, false) "
        "AND NOT coalesce(c.outlawed, false) "
        "AND (c.home_id IN $nodes OR c.council_of IN $rulers OR c.justice_of IN $rulers "
        "OR c.id IN $extra) "
        "RETURN c.id, c.dob, coalesce(c.gender, ''), c.roles, coalesce(c.is_noble, false), "
        "coalesce(c.visible_traits, []), coalesce(c.hidden_traits, []), "
        "coalesce(c.values, []), coalesce(c.council_of, ''), coalesce(c.home_id, ''), "
        "coalesce(c.justice_of, '') ORDER BY c.id ASC",
        {"nodes": sorted(node_fort), "rulers": ruler_cids, "extra": sorted(extra)})
    for (cid, dob, gender, roles, noble, vis, hid, vals, council, home, jof) in rows:
        cid = str(cid)
        roles = [str(r) for r in (roles or [])]
        s.chars[cid] = {
            "age": _age(dob, day_ord) if dob is not None else 30,
            "gender": str(gender), "roles": roles, "player": "Player" in roles,
            "noble": bool(noble),
            "traits": {str(t) for t in list(vis or []) + list(hid or []) if t},
            "values": {str(v) for v in (vals or []) if v},
            "council_of": str(council), "home": house_fort.get(cid, node_fort.get(str(home), str(home))),
            "justice_of": str(jof),
            "role_key": household_generator.role_key_of(roles) or "",
        }
    cast = sorted(s.chars)
    if not cast:
        return s

    try:
        from db import dungeon as _dg_ci, plot_keep
        s.imprisoned = ({str(c) for c in (_dg_ci.celled_cids(conn) or ()) if str(c) in s.chars}
                        | plot_keep.gaoled_ids(conn, cast, day_ord))
        s.guarded = {c for c in house_fort if c in s.chars and _dg_ci.is_guarded(conn, c)}
    except Exception:
        s.imprisoned = {str(r[0]) for r in _rows(
            conn, "MATCH (c:Character)-[:PRISONER_OF]->(:TitleNode) WHERE c.id IN $ids "
                  "RETURN DISTINCT c.id ORDER BY c.id ASC", {"ids": cast})}

    ids = {"cids": cast}
    for a, b in _rows(conn, "MATCH (a:Character)-[:IS_RIVAL]-(b:Character) "
                            "WHERE a.id IN $cids AND b.id IN $cids RETURN a.id, b.id", ids):
        s.rival.add((str(a), str(b)))
    for rel, bag in (("IS_FRIEND", s.friend), ("IS_LOVER", s.lover)):
        for a, b in _soft(conn, f"MATCH (a:Character)-[:{rel}]-(b:Character) "
                                f"WHERE a.id IN $cids AND b.id IN $cids RETURN a.id, b.id", ids):
            bag.add((str(a), str(b)))
    for a, b in _rows(conn, "MATCH (a:Character)-[:IS_PARENT_OF]->(b:Character) "
                            "WHERE a.id IN $cids OR b.id IN $cids RETURN a.id, b.id", ids):
        s.parent_of.add((str(a), str(b)))
    for a, b in _rows(conn, "MATCH (a:Character)-[:MARRIED_TO]->(b:Character) "
                            "WHERE a.id IN $cids RETURN a.id, b.id", ids):
        s.spouse.add((str(a), str(b)))
        s.spouse.add((str(b), str(a)))
    for a, b in _soft(conn, "MATCH (a:Character)-[e:ESTEEM_OF]->(b:Character) "
                            "WHERE a.id IN $cids AND b.id IN $cids "
                            "AND coalesce(e.reproach, false) = true RETURN a.id, b.id", ids):
        s.reproach.add((str(a), str(b)))

    for a, b, sc in _soft(conn, "MATCH (a:Character)-[o:OPINION_OF]->(b:Character) "
                                "WHERE a.id IN $cids AND b.id IN $cids AND o.score <= $lo "
                                "RETURN a.id, b.id, o.score ORDER BY a.id ASC, b.id ASC",
                          {"cids": cast, "lo": ILL_WILL_FLOOR}):
        s.ill[(str(a), str(b))] = int(sc or 0)

    # Grudges a soul actually KNOWS of (KNOWS_DEED) - an unlearned secret moves
    # nobody. Belief 'disbelieved' is no knowledge.
    try:
        from db import deeds
        word_cols = deeds.has_word_cols(conn)
    except Exception:
        word_cols = False
    belief_f = "AND coalesce(kd.belief, '') <> 'disbelieved' AND NOT coalesce(d.rumour, false) " if word_cols else ""
    for k, doer, vic, kind in _soft(
            conn,
            "MATCH (doer:Character)-[ra:INVOLVED_IN]->(d:Deed)<-[rv:INVOLVED_IN]-(vic:Character), "
            "(k:Character)-[kd:KNOWS_DEED]->(d) "
            "WHERE k.id IN $cids AND (doer.id IN $cids OR vic.id IN $cids) "
            f"{belief_f}"
            "AND d.kind IN $kinds "
            "AND ra.role IN ['actor', 'vassal', 'offender', 'jilter', 'breaker'] "
            "AND rv.role IN ['victim', 'lord', 'offended', 'jilted', 'broken'] "
            "RETURN k.id, doer.id, vic.id, d.kind ORDER BY d.id ASC, k.id ASC",
            {"cids": cast, "kinds": _WRONG_KINDS}):
        s.wrongs.setdefault(str(k), []).append((str(doer), str(vic), str(kind)))
    # A secret child's blood claim known to a soul (mother, protector, courtier)
    if heirs_extra or tids:
        for kn, ch, tid in _soft(
                conn,
                "MATCH (kn:Character)-[kd:KNOWS_DEED]->(d:Deed)<-[rc:INVOLVED_IN]-(ch:Character)"
                "-[cl:CLAIM_ON]->(t:TitleNode) "
                "WHERE kn.id IN $cids AND rc.role IN ['child', 'subject'] AND t.id IN $tids "
                f"{belief_f}"
                "RETURN kn.id, ch.id, t.id ORDER BY kn.id ASC, ch.id ASC, t.id ASC",
                {"cids": cast, "tids": tids}):
            s.secret_claim.setdefault(str(kn), set()).add((str(ch), str(tid)))

    for rel, bag in (("FOLLOWS_RELIGION", s.faith), ("SECRETLY_FOLLOWS", s.secret_faith)):
        for c, r in _soft(conn, f"MATCH (c:Character)-[:{rel}]->(r:ReligionNode) "
                                f"WHERE c.id IN $cids RETURN c.id, r.id ORDER BY c.id ASC", ids):
            bag.setdefault(str(c), str(r))
    if tids:
        for t, r in _soft(conn, "MATCH (t:TitleNode)-[:STATE_RELIGION]->(r:ReligionNode) "
                                "WHERE t.id IN $tids RETURN t.id, r.id ORDER BY t.id ASC", {"tids": tids}):
            s.state_faith.setdefault(str(t), str(r))
    try:
        s.skills = _skills.skills_of(conn, cast)
    except Exception:
        s.skills = {}

    # per-court cast: ruler, councillors, nobles, heirs/claimants, spouse
    for court_id, c in courts.items():
        ruler = c["ruler"]
        rtids = set((rulers.get(ruler) or {}).get("tids", []))
        tier, staff = set(), set()
        for cid, ch in s.chars.items():
            if ch["player"] or cid in s.imprisoned or ch["age"] < ages.ADULT_AGE:
                continue
            at_court = ch["home"] == court_id
            if cid != ruler and not at_court:
                continue                      # a claimant, heir, councillor or spouse who lives elsewhere is no local
            seated = ch["council_of"] == ruler or ch["justice_of"] == ruler
            heirish = any(t in rtids for t in s.heir.get(cid, ())) or bool(s.claim.get(cid, set()) & rtids)
            wedded = (ruler, cid) in s.spouse
            if cid == ruler or seated or heirish or wedded or ch["noble"]:
                tier.add(cid)
            else:
                staff.add(cid)
        c["tier"], c["staff"] = sorted(tier), sorted(staff)
    return s


# --------------------------------------------------------------------------
# the motive
# --------------------------------------------------------------------------
def _tol(s: _Snap, a: str, b: str, ruler: str) -> int | None:
    from db import religion_catalog as rc
    fa = s.secret_faith.get(a) or s.faith.get(a)
    fb = s.faith.get(b) or s.state_faith.get((s.titles_of.get(ruler) or [""])[0])
    if not fa or not fb:
        return None
    try:
        return int(rc.tolerance(fa, fb))
    except Exception:
        return None


def motive_score(s: _Snap, actor: str, target: str, court_id: str) -> tuple[int, dict]:
    """(score, reasons): the actor's reasons to move against the target, from
    real graph facts the actor holds, then his traits and conscience. Traits
    alone never invent a plot: the structural terms must reach GRIEVANCE_FLOOR
    before any modifier counts."""
    a, t = s.chars.get(actor), s.chars.get(target)
    if not a or not t or actor == target or a["player"] or a["age"] < 16:
        return 0, {}
    if actor in s.imprisoned or target in s.imprisoned:
        return 0, {}
    ctx = s.courts.get(court_id) or {}
    ruler = ctx.get("ruler", "")
    r: dict[str, int] = {}
    rival = (actor, target) in s.rival
    if (actor, target) in s.friend or (actor, target) in s.lover:
        if not rival:
            return 0, {}
    if rival:
        r["rival"] = 26

    rtids = set(s.titles_of.get(ruler, ()))
    ah = s.heir.get(actor, {})
    th = s.heir.get(target, {})
    ambitious = "Ambitious" in a["traits"]
    for tid, arank in sorted(ah.items()):
        if tid not in rtids:
            continue
        if target == ruler and arank == 1:
            r["blocked_heir"] = max(r.get("blocked_heir", 0), 34 if ambitious else 24)
        trank = th.get(tid)
        if trank is not None and 1 <= trank < arank <= 4:
            r["blocked_heir"] = max(r.get("blocked_heir", 0), 38 if ambitious else 28)
    if "blocked_heir" in r:
        if (actor, target) in s.parent_of and not (a["traits"] & {"Callous", "Sadistic", "Kinslayer"}):
            r.pop("blocked_heir")
        elif (target, actor) in s.parent_of and not (a["traits"] & {"Ambitious", "Vengeful", "Callous"}):
            r["blocked_heir"] = r["blocked_heir"] - 14

    ttids = set(s.titles_of.get(target, ()))
    if s.claim.get(actor, set()) & ttids:
        r["claim"] = 28
    elif any(tid in ttids for (_ch, tid) in s.secret_claim.get(actor, ())):
        r["claim"] = 22

    kin_a = s.close_kin_of(actor)
    fg = bw = 0
    for doer, vic, kind in s.wrongs.get(actor, ()):
        if kind == "refused_fealty":
            if doer == target and vic == actor:
                fg = max(fg, 24)
            elif doer == actor and vic == target:
                fg = max(fg, 18)
        elif doer == target and (vic == actor or vic in kin_a):
            if kind in _HEAVY_WRONGS:
                bw = max(bw, 36 if (vic != actor or kind in ("poison", "prisoner_tortured")) else 20)
            else:
                bw = max(bw, 20)
    if fg:
        r["fealty_grudge"] = fg
    if bw:
        r["blood_wrong"] = bw

    if target == ruler or ruler == actor:
        top = s.top_of.get(target) or s.top_of.get(ruler) or ""
        pres = float(((s.fin.get("pressure") or {}).get(top) or {}).get("v") or 0.0) if isinstance(s.fin, dict) else 0.0
        if pres >= 35.0:
            r["rising_pressure"] = int(min(18, (pres - 25.0) * 0.4))

    tol = _tol(s, actor, target, ruler)
    if tol is not None:
        zeal = bool(a["traits"] & {"Zealous", "Heretic"})
        if tol == 0:
            r["faith"] = 28 if zeal else 18
        elif tol == 1:
            r["faith"] = 18 if "Zealous" in a["traits"] else 10
    if (actor, target) in s.reproach:
        r["envy"] = 12
    ow = s.ill.get((actor, target))
    if ow is not None:
        r["ill_will"] = 24 if ow <= -60 else (16 if ow <= -40 else 8)
    if (t["council_of"] == ruler and ruler and target != ruler and a["home"] == court_id
            and not a["council_of"] and ("Ambitious" in a["traits"] or "Greedy" in a["traits"])):
        r["council_ambition"] = COUNCIL_AMBITION_PTS
    if (target == ruler and a["role_key"] in ("steward", "seneschal", "chamberlain")
            and (a["traits"] & {"Greedy", "Embezzler"}) and ctx.get("gold", 0) >= 120):
        r["steward_greed"] = 22

    base = sum(r.values())
    if base < GRIEVANCE_FLOOR:
        return 0, r
    score = base
    for tr, v in _PUSH_TRAITS.items():
        if tr in a["traits"]:
            score += v
    if "Vengeful" in a["traits"] and ({"rival", "fealty_grudge", "blood_wrong"} & set(r)):
        score += 12
    for tr, v in _BRAKE_TRAITS.items():
        if tr in a["traits"]:
            score -= v
    if "Loyal" in a["traits"] and (target == ruler or a["council_of"] == target):
        score -= 18
    for v in _WRONG_HONEST:
        if v in a["values"]:
            score -= 8
    return int(score), r


def pick_plot_kind_and_aim(s: _Snap, actor: str, target: str, court_id: str,
                           score: int, reasons: dict) -> tuple[str, str] | None:
    """(kind, aim) or None. A target outside the court (the actor's liege, the
    player among them) can only be reached by dues or slander; nothing lethal
    is ever started by rule against the player."""
    a, t = s.chars.get(actor), s.chars.get(target)
    if not a or not t:
        return None
    ctx = s.courts.get(court_id) or {}
    ruler = ctx.get("ruler", "")
    remote = target not in set(ctx.get("tier", ())) | set(ctx.get("staff", ()))
    if remote or t["player"]:
        if actor != ruler:
            return None
        if score < MOTIVE_THRESHOLD:
            return None
        return ("undermine", "dues" if {"fealty_grudge", "rising_pressure"} & set(reasons) else "slander")
    tr = a["traits"]
    lethal_driver = bool({"blocked_heir", "claim", "blood_wrong"} & set(reasons)) or (
        "rival" in reasons and bool(tr & {"Murderer", "Sadistic", "Vengeful", "Schemer"})) or (
        reasons.get("faith", 0) >= 28 and "Zealous" in tr)
    barred = "Compassionate" in tr and "blood_wrong" not in reasons
    if score >= KILL_SCORE_GATE and lethal_driver and not barred:
        blade = (s.skill(actor, "martial") >= s.skill(actor, "intrigue") + 3
                 or bool(tr & {"Brave", "Wrathful"})) and "Craven" not in tr
        return ("kill", "blade" if blade else "poison")
    if target == ruler and ("steward_greed" in reasons or a["role_key"] in ("steward", "seneschal", "chamberlain")
                            or "Embezzler" in tr):
        return ("undermine", "skim")
    if t["council_of"] == ruler and ruler and target != ruler:
        return ("undermine", "council")
    return ("undermine", "slander")


# --------------------------------------------------------------------------
# strength, secrecy, watch
# --------------------------------------------------------------------------
def _fit_bonus(aim: str, role_key: str) -> int:
    if role_key and role_key in JOB_FIT_ROLES.get(aim, ()):
        return _FIT_BONUS.get(aim, 12)
    return 10 if aim == "poison" else 6


def _strength_secrecy(s: _Snap, plot_aim: str, members: list[dict], watch: int) -> tuple[int, int]:
    leader = next((m for m in members if m["role"] == "leader"), None)
    if leader is None:
        return 5, 5
    lc = leader["cid"]
    intr = s.skill(lc, "intrigue")
    if plot_aim == "blade":
        intr = (intr + s.skill(lc, "martial")) // 2
    strength = intr * 2
    for m in members:
        if m["role"] == "recruit":
            strength += _fit_bonus(plot_aim, (s.chars.get(m["cid"]) or {}).get("role_key", "")) + s.skill(m["cid"], "intrigue") // 2
        elif m["role"] == "supporter":
            strength += 8 + s.skill(m["cid"], "intrigue") // 3
    secrecy = (85 - 7 * (len(members) - 1) + (8 if s.trait(lc, "Deceitful") else 0)
               - max(0, watch - s.skill(lc, "intrigue")))
    return _clamp(5, 100, int(strength)), _clamp(5, 95, int(secrecy))


def _guard_of(world: dict, leader: str, ruler: str, target: str) -> str:
    """Whose spymaster watches this plot: the court's ruler's, unless the ruler
    IS the plotter (a vassal in his own castle) - then the target liege's."""
    return target if (ruler == leader and target in world["rulers"]) else ruler


def _watch_for(conn, s: _Snap, guard: str, leader: str, target: str, member_cids: set,
               day_ord: int) -> tuple[int, str, bool]:
    """(watch, spymaster_cid, spy_is_home): a spymaster at home and outside the
    plot raises the bar; otherwise the target's own wits are all the guard."""
    spy = ""
    home = False
    if guard:
        try:
            from db import officer_missions
            spy = str(officer_missions.seat_holder(conn, guard, "spymaster") or "")
            if spy and spy not in s.imprisoned:
                home = bool(officer_missions.at_home_watching(s.fin if isinstance(s.fin, dict) else {}, spy, day=day_ord))
        except Exception:
            spy, home = "", False
    t_intr = s.skill(target, "intrigue")
    if home and spy not in member_cids:
        watch = int(s.skill(spy, "intrigue") * 1.15)
    else:
        watch = int(t_intr * 0.65)
    watch += (8 if s.trait(target, "Paranoid") else 0) - (5 if s.trait(target, "Trusting") else 0)
    return max(0, watch), spy, home and spy not in member_cids


def _leak_p(s: _Snap, m: dict, plot: dict, watch: int) -> float:
    base = LEAK_BASE.get(m["role"], 0.02)
    cid = m["cid"]
    f = 1.0
    for tr, mult in (("Deceitful", 0.55), ("Schemer", 0.60), ("Patient", 0.80),
                     ("Honest", 1.85), ("Drunkard", 1.65), ("Gregarious", 1.25),
                     ("Impatient", 1.25), ("Trusting", 1.30)):
        if s.trait(cid, tr):
            f *= mult
    tgt = plot["target_id"]
    if s.kin(cid, tgt) or (cid, tgt) in s.friend:
        f *= 1.50
    if cid in s.guarded:
        f *= 2.0
    return _clamp(LEAK_MIN, LEAK_MAX, base * f * (1.0 + (watch - s.skill(cid, "intrigue")) / 30.0))


# --------------------------------------------------------------------------
# the weekly step of one court
# --------------------------------------------------------------------------
def _outcomes():
    from db import court_plot_outcomes
    return court_plot_outcomes


def _ctx(court: dict, watch: int) -> dict:
    return {"court_id": court["court_id"], "county_id": court.get("county_id", ""),
            "ruler_cid": court["ruler"], "ruler_top_tid": court.get("top_tid", ""),
            "watch": int(watch)}


def _expose(conn, plot, members, court, watch, day_ord, events_out, stats, informer="") -> bool:
    """Hand an exposed plot to the outcomes engine; True when it ended."""
    try:
        _outcomes().resolve_exposure(conn, plot, members, _ctx(court, watch), day_ord,
                                     informer_cid=informer, after_strike=False,
                                     crime_override="", events_out=events_out)
    except ImportError:
        return False
    stats["exposed"] += 1
    return True


def _recruit_step(conn, s: _Snap, plot: dict, members: list[dict], court: dict, watch: int,
                  day_ord: int, step_min: int, week_idx: int, events_out, stats) -> bool:
    """Supporters pledge; the leader makes at most one approach. True when the
    plot was exposed by a refusal that told."""
    from db import plot_keep, plots
    pid, aim, tgt, ldr = plot["id"], plot["aim"], plot["target_id"], plot["leader_id"]
    ruler, court_id = court["ruler"], court["court_id"]
    member_cids = {m["cid"] for m in members}
    det = dict(plot.get("detail_obj") or {})
    refused = list(det.get("refused") or [])
    tier = set(court["tier"])
    changed = False

    for cand in plots.would_be_supporters(conn, pid):
        if cand in member_cids or cand in s.imprisoned or cand not in tier or cand == ruler:
            continue
        if plots.add_member(conn, pid, cand, "supporter", job="", since_min=step_min, place_id=court_id):
            member_cids.add(cand)
            changed = True

    strength, _sec = _strength_secrecy(s, aim, plots.members_of(conn, pid) if changed else members, watch)
    if strength < watch + 35:
        pool_fit = [c for c in court["tier"] + court["staff"]
                    if c not in member_cids and c not in refused and c != tgt and c != ruler
                    and c not in s.imprisoned and c in s.chars]
        has_fit = any(m["role"] == "recruit" and (s.chars.get(m["cid"]) or {}).get("role_key") in JOB_FIT_ROLES.get(aim, ())
                      for m in members)
        scored = []
        for c in pool_fit:
            ms, _r = motive_score(s, c, tgt, court_id)
            scored.append((ms, c))
        cand, role, job = "", "supporter", ""
        if not has_fit:
            fit = [(ms, c) for ms, c in scored
                   if s.chars[c]["role_key"] in JOB_FIT_ROLES.get(aim, ())]
            if fit:
                cand = sorted(fit, key=lambda x: (-x[0], x[1]))[0][1]
                role, job = "recruit", plot_keep.job_for_member(conn, cand, plot)
            else:
                ins = [(ms, c) for ms, c in scored if c in tier]
                if ins:
                    cand = sorted(ins, key=lambda x: (-x[0], x[1]))[0][1]
                    role, job = "recruit", plot_keep.job_for_member(conn, cand, plot)
        if not cand:
            ins = [(ms, c) for ms, c in scored if c in tier and ms > 0]
            if ins:
                cand = sorted(ins, key=lambda x: (-x[0], x[1]))[0][1]
        if cand:
            ct = s.chars[cand]["traits"]
            ms = dict(((c, m) for m, c in scored)).get(cand, 0)
            accept = (ms * 0.6 + max(s.skill(ldr, "diplomacy"), s.skill(ldr, "intrigue")) * 0.8
                      - (20 if ("Loyal" in ct and tgt == ruler) else 0)
                      - (16 if "Honest" in ct else 0) - (14 if "Just" in ct else 0)
                      + (12 if ct & {"Deceitful", "Schemer"} else 0) + (10 if "Greedy" in ct else 0))
            if cand in s.guarded or ldr in s.guarded:
                accept *= 0.5
            if accept >= 10:
                delta = int((h01(f"cplot_ask|{pid}|{cand}|{week_idx}") - 0.5) * 30)
                if accept + delta >= ACCEPT_THRESHOLD:
                    if plots.add_member(conn, pid, cand, role, job=job, since_min=step_min, place_id=court_id):
                        changed = True
                elif accept + delta <= TELL_THRESHOLD and (ct & set(_WRONG_HONEST) or s.kin(cand, tgt)):
                    refused = (refused + [cand])[-REFUSED_MAX:]
                    det["refused"] = refused
                    plots.save_detail(conn, pid, det)
                    plot["detail_obj"] = det
                    fresh = plots.get_plot(conn, pid) or plot
                    return _expose(conn, fresh, plots.members_of(conn, pid), court, watch,
                                   day_ord, events_out, stats, informer=cand)
                else:
                    refused = (refused + [cand])[-REFUSED_MAX:]
                    det["refused"] = refused
                    plots.save_detail(conn, pid, det)
                    plot["detail_obj"] = det
    return False


def _step_plot(conn, s: _Snap, world: dict, plot: dict, members: list[dict], court: dict,
               day_ord: int, step_min: int, week_idx: int, events_out, stats) -> None:
    from db import deeds, plots
    pid, aim, tgt, ldr = plot["id"], plot["aim"], plot["target_id"], plot["leader_id"]
    ruler, court_id = court["ruler"], court["court_id"]
    member_cids = {m["cid"] for m in members}
    now_state = plot["state"]

    # presence: a plot inside the court needs its leader and target to STAND at the court. One who travels (crusade,
    # pilgrimage, company) keeps the plot waiting; one who has moved away (married out, rehomed) ends it. Only a ruler's
    # dues/slander plot against a target outside the court (his liege, the player) reaches beyond the walls.
    reach_out = aim in _REMOTE_AIMS and ldr == ruler
    moved = ((ldr != ruler and (s.chars.get(ldr) or {}).get("home") != court_id)
             or (not reach_out and tgt != ruler and (s.chars.get(tgt) or {}).get("home") != court_id))
    if moved and ldr in s.chars and tgt in s.chars:
        plots.set_state(conn, pid, "abandoned", now_min=step_min)
        stats["abandoned"] += 1
        return
    if ldr in s.abroad or (not reach_out and tgt in s.abroad):
        return

    # natural abandonment: a dead, outlawed or gaoled hand; a vanished seat; a cold motive
    gone = (ldr not in s.chars or tgt not in s.chars or ldr in s.imprisoned or tgt in s.imprisoned
            or (aim == "council" and (s.chars.get(tgt) or {}).get("council_of") != ruler))
    if not gone:
        ms, _r = motive_score(s, ldr, tgt, court_id)
        gone = ms < ABANDON_MOTIVE_FLOOR
    if not gone and now_state == "ripe" and step_min >= plot["started_min"] + STALE_WEEKS * 7 * 1440:
        gone = True
    if gone:
        plots.set_state(conn, pid, "abandoned", now_min=step_min)
        stats["abandoned"] += 1
        return

    guard = _guard_of(world, ldr, ruler, tgt)
    watch, spy, spy_home = _watch_for(conn, s, guard, ldr, tgt, member_cids, day_ord)

    # per-member weekly leak: every extra mouth raises success AND discovery
    for m in members:
        if m["cid"] not in s.chars:
            continue
        if h01(f"cplot_leak|{pid}|{m['cid']}|{week_idx}") >= _leak_p(s, m, plot, watch):
            continue
        informer, ended = "", False
        if spy_home and spy and h01(f"cplot_leak_to|{pid}|{m['cid']}|{week_idx}") < SPY_FINDS_DIRECT:
            informer = spy
        else:
            pool = sorted(c for c in court["tier"] + court["staff"]
                          if c not in member_cids and c != tgt and c not in s.imprisoned)
            ruler_hears = (ruler in s.chars and ruler not in member_cids and ruler != ldr and ruler != tgt
                           and ruler not in s.imprisoned and ruler not in s.abroad)
            pool = [c for c in pool if c != ruler] + ([ruler] if ruler_hears else [])
            if pool:
                hearer = pool[int(h01(f"cplot_hear|{pid}|{m['cid']}|{week_idx}") * len(pool)) % len(pool)]
                deeds.learn(conn, hearer, f"deed_plot_begun_{pid}", "told", step_min,
                            source=m["cid"], queue=False)
                stance = ""
                if deeds.has_stance_cols(conn):
                    row = _one(conn, "MATCH (k:Character {id: $k})-[kd:KNOWS_DEED]->(d:Deed {id: $d}) "
                                     "RETURN coalesce(kd.stance, '') ORDER BY kd.minute DESC LIMIT 1",
                               {"k": hearer, "d": f"deed_plot_begun_{pid}"})
                    stance = str(row[0] or "") if row else ""
                if hearer == ruler or plots.stance_bucket(stance) == "against":
                    informer = hearer
        if informer:
            fresh = plots.get_plot(conn, pid) or plot
            if _expose(conn, fresh, plots.members_of(conn, pid), court, watch, day_ord,
                       events_out, stats, informer=informer):
                return

    if _recruit_step(conn, s, plot, members, court, watch, day_ord, step_min, week_idx,
                     events_out, stats):
        return

    members = plots.members_of(conn, pid)
    strength, secrecy = _strength_secrecy(s, aim, members, watch)
    plots.step_plot(conn, pid, step_min, strength=strength, secrecy=secrecy)
    plot = plots.get_plot(conn, pid) or plot
    if plot["state"] != "ripe":
        return

    tr = s.chars.get(ldr, {}).get("traits", set())
    age_w = (step_min - plot["started_min"]) // (7 * 1440)
    strike = strength >= watch + STRIKE_MARGIN
    if not strike and age_w >= IMPATIENT_WEEKS:
        if tr & {"Impatient", "Wrathful", "Brave"}:
            strike = True
        elif tr & {"Craven", "Patient"}:
            if strength < watch - 15:
                plots.set_state(conn, pid, "abandoned", now_min=step_min)
                stats["abandoned"] += 1
                return
            strike = True
        else:
            strike = strength >= watch - 5
    if not strike:
        return
    try:
        res = _outcomes().resolve_strike(conn, plot, members, _ctx(court, watch), day_ord,
                                         events_out=events_out) or {}
    except ImportError:
        return
    if res.get("state") == "abandoned":
        stats["abandoned"] += 1
        return
    if res.get("deferred") or not res.get("ok"):
        return                                  # nothing happened; the plot waits and tries again
    stats["struck"] += 1
    after = plots.get_plot(conn, pid) or {}
    if after.get("state") == "succeeded":
        stats["succeeded"] += 1
    if res.get("exposed") or after.get("state") == "exposed":
        stats["exposed"] += 1


def _genesis(conn, s: _Snap, world: dict, court: dict, active: list[dict], ended: list[dict],
             day_ord: int, step_min: int, week_idx: int, stats) -> None:
    from db import plots
    court_id, ruler = court["court_id"], court["ruler"]
    busy = {p["leader_id"] for p in active}
    pairs = {(p["leader_id"], p["target_id"], p["kind"], p["aim"]) for p in active}
    cooling: set[str] = set()
    for p in ended:
        cd = COOLDOWN_DAYS.get(p["state"], 0)
        if cd and step_min < int(p["last_step_min"] or p["started_min"]) + cd * 1440:
            cooling.add(p["leader_id"])
    tier = court["tier"]
    liege = court.get("liege", "")
    for actor in tier:
        if actor in busy or actor in cooling or actor not in s.chars:
            continue
        targets = [t for t in tier if t != actor]
        if actor == ruler and liege and liege in s.chars and liege not in targets:
            targets.append(liege)
        best = (0, "", {})
        for tgt in targets:
            sc, rs = motive_score(s, actor, tgt, court_id)
            if sc > best[0] or (sc == best[0] and sc and tgt < best[1]):
                best = (sc, tgt, rs)
        score, tgt, reasons = best
        if score < MOTIVE_THRESHOLD or not tgt:
            continue
        p_start = min(P_START_MAX, P_START_BASE + (score - MOTIVE_THRESHOLD) * P_START_SLOPE)
        if actor in s.guarded:
            p_start *= 0.5
        if h01(f"cplot_gen|{court_id}|{actor}|{tgt}|{week_idx}") >= p_start:
            continue
        pick = pick_plot_kind_and_aim(s, actor, tgt, court_id, score, reasons)
        if not pick or (actor, tgt, pick[0], pick[1]) in pairs:
            continue
        kind, aim = pick
        ripe_min = step_min + RIPE_MINUTES + (7 * 1440 if s.trait(actor, "Patient") else 0)
        top_reason = max(sorted(reasons), key=lambda k: reasons[k]) if reasons else ""
        guard = _guard_of(world, actor, ruler, tgt)
        watch, _spy, _home = _watch_for(conn, s, guard, actor, tgt, {actor}, day_ord)
        fake = [{"cid": actor, "role": "leader", "job": "", "since_min": step_min}]
        strength, secrecy = _strength_secrecy(s, aim, fake, watch)
        pid = plots.create_plot(
            conn, kind=kind, aim=aim, leader_id=actor, target_id=tgt, court_id=court_id,
            started_min=step_min, ripe_min=ripe_min, strength=strength, secrecy=secrecy,
            detail={"c4_plot": True, "origin": "court_plot", "motive": top_reason},
            leader_job=s.chars[actor]["role_key"], state="brewing", place_id=court_id,
            record_deed=True)
        if pid:
            stats["started"] += 1
            busy.add(actor)
            pairs.add((actor, tgt, kind, aim))


def _fort_county(conn, fort_ids: list[str]) -> dict[str, str]:
    out: dict[str, str] = {}
    if not fort_ids:
        return out
    for q in ("MATCH (c:LocationNode)-[:CONTAINS]->(f:LocationNode) WHERE f.id IN $f "
              "AND c.type = 'County' RETURN f.id, c.id ORDER BY f.id ASC, c.id ASC",
              "MATCH (c:LocationNode)-[:CONTAINS]->(:LocationNode)-[:CONTAINS]->(f:LocationNode) "
              "WHERE f.id IN $f AND c.type = 'County' RETURN f.id, c.id ORDER BY f.id ASC, c.id ASC"):
        for f, c in _rows(conn, q, {"f": fort_ids}):
            out.setdefault(str(f), str(c))
    return out


def _run_scheduled_courts(conn, world: dict, excluded: set, fin_state: dict, day_ord: int,
                          events_out, stats) -> None:
    from db import plots
    wd = int(day_ord) % 7
    week_idx = int(day_ord) // 7
    step_min = int(day_ord) * 1440 + 13 * 60
    rulers = world["rulers"]

    active_rows = _rows(conn, f"MATCH (p:PlotNode) WHERE p.state IN ['brewing', 'ripe'] "
                              f"RETURN {plots._PLOT_COLS} ORDER BY p.started_min ASC, p.id ASC")
    # C8: depose / betray plots are stepped, struck and abandoned by their own engines (plot_depose.weekly_pass ...),
    # never by C4's motive measure (which knows only kill/undermine); they still count as the leader's busy plot below
    active_c4 = [p for p in (plots._row_to_plot(r) for r in active_rows)
                 if is_c4_plot(p) and p.get("kind") not in ("depose", "betray")]

    cands: dict[str, str] = {}   # court_id -> ruler
    for court, ruler in world["court_ruler"].items():
        if court_weekday(court) == wd:
            cands[court] = ruler
    for p in active_c4:
        c = p["court_id"]
        if c and court_weekday(c) == wd and c not in cands:
            cands[c] = world["court_ruler"].get(c, "")
    if not cands:
        return

    courts: dict[str, dict] = {}
    for court_id, ruler in sorted(cands.items()):
        if court_id in excluded:
            continue
        if ruler and (rulers.get(ruler) or {}).get("player"):
            continue                        # the player's own holdings are C2's
        if not ruler:
            try:
                from db import household_roles
                ruler = str(household_roles.lord_of_keep(conn, court_id) or "")
            except Exception:
                ruler = ""
            if not ruler or ruler not in rulers or rulers[ruler].get("player"):
                continue
        rinfo = rulers.get(ruler) or {}
        liege = world["liege_of"].get(ruler, "")
        courts[court_id] = {"court_id": court_id, "ruler": ruler, "liege": liege,
                            "top_tid": rinfo.get("top_tid", ""), "gold": rinfo.get("gold", 0)}
    if not courts:
        return

    plots_today = [p for p in active_c4 if p["court_id"] in courts]
    members_by_pid = plots.members_bulk(conn, [p["id"] for p in plots_today]) if plots_today else {}
    county = _fort_county(conn, sorted(courts))
    for cid, c in courts.items():
        c["county_id"] = county.get(cid, "")
    s = _load_snap(conn, world, courts, day_ord, plots_today, members_by_pid, fin_state)
    s.courts = courts
    if plots_today:
        from db import plot_strike
        s.abroad = plot_strike._abroad_set(conn)
    for court_id in sorted(courts):
        court = courts[court_id]
        stats["courts"] += 1
        try:
            mine = [p for p in plots_today if p["court_id"] == court_id]
            for p in mine:
                if p["leader_id"] == "" or p["target_id"] == "":
                    continue
                _step_plot(conn, s, world, p, members_by_pid.get(p["id"], []), court,
                           day_ord, step_min, week_idx, events_out, stats)
            # read AFTER the steps: a plot that struck or was exposed a moment ago
            # has freed its leader, but he is cooling, not free to start again
            # a soul who leads a c2 plot here (the player visited and left) is as busy as one with a c4 plot
            from db import plot_keep
            allp = [p for p in plots.plots_at_court(conn, court_id, include_ended=True)
                    if is_c4_plot(p) or plot_keep.is_c2_plot(p)]
            live = [p for p in allp if p["state"] in plots.ACTIVE_STATES]
            done = [p for p in allp if p["state"] in plots.TERMINAL_STATES]
            _genesis(conn, s, world, court, live, done, day_ord, step_min, week_idx, stats)
        except Exception as exc:
            import traceback
            print(f"[court_plots] court {court_id[:12]} day {day_ord} skipped: {exc}")
            traceback.print_exc()


# --------------------------------------------------------------------------
# a poisoned lord off-screen is physicked like one in the player's keep
# --------------------------------------------------------------------------
def _daily_offscreen_poison_care(conn, world_fn, day_ord: int, excluded_live: set) -> int:
    """The idle engine's physician errands run only in the fort the player
    stands in. Elsewhere a doomed poison victim would die on doom_day whatever
    his court's physician could do, so this runs the same conditions.treat. A
    healer who sits in the plot withholds the antidote. ONE flat query on a
    quiet day (it returns nothing)."""
    rows = _rows(conn, "MATCH (c:Character) WHERE coalesce(c.sick_fate, '') = 'doomed' "
                       "AND NOT coalesce(c.is_dead, false) AND NOT 'Player' IN c.roles "
                       "RETURN c.id, coalesce(c.home_id, ''), coalesce(c.temp_traits, '[]') "
                       "ORDER BY c.id ASC")
    if not rows:
        return 0
    home_fort = _home_to_fort(conn, [r[1] for r in rows])   # the fort, whether home_id is it, a Structure or a Room
    todo = []
    for cid, home, raw in rows:
        home = home_fort.get(str(home or ""), str(home or ""))
        if home in excluded_live:
            continue
        try:
            items = json.loads(raw) if isinstance(raw, str) else []
        except Exception:
            items = []
        for it in items if isinstance(items, list) else []:
            c = it.get("cond") if isinstance(it, dict) else None
            if (isinstance(c, dict) and c.get("kind") == "poison"
                    and int(c.get("doom_day") or 0) > day_ord
                    and int(c.get("doom_roll_day") or 0) < day_ord):
                todo.append((str(cid), str(home)))
                break
    if not todo:
        return 0
    from db import conditions, household_generator, plot_keep
    pats = sorted({c for c, _h in todo})
    homes = sorted({h for _c, h in todo if h})
    # members of lethal poison plots aimed at these patients (they withhold care)
    withheld: dict[str, set] = {}
    for tid, mid in _rows(conn, "MATCH (m:Character)-[:IN_PLOT]->(p:PlotNode) "
                                "WHERE p.target_id IN $t AND p.kind = 'kill' AND p.aim = 'poison' "
                                "AND p.state IN ['brewing', 'ripe', 'struck', 'succeeded'] "
                                "RETURN p.target_id, m.id ORDER BY p.target_id ASC, m.id ASC",
                          {"t": pats}):
        withheld.setdefault(str(tid), set()).add(str(mid))
    docs: dict[str, list[str]] = {}
    ruler_of_home: dict[str, str] = {}
    if homes:
        node_fort = _fort_nodes(conn, homes)
        for cid, home, roles in _rows(
                conn, "MATCH (c:Character) WHERE c.home_id IN $h AND NOT coalesce(c.is_dead, false) "
                      "RETURN c.id, c.home_id, c.roles ORDER BY c.id ASC", {"h": sorted(node_fort)}):
            if household_generator.role_key_of(list(roles or [])) == "physician":
                docs.setdefault(node_fort.get(str(home), str(home)), []).append(str(cid))
        world = world_fn()
        ruler_of_home = dict(world["court_ruler"])
    held = plot_keep.gaoled_ids(conn, [d for v in docs.values() for d in v], day_ord)
    chaplains: dict[str, str] = {}
    treated = 0
    for patient, home in todo:
        healer = ""
        for d in docs.get(home, ()):
            if d not in held and d not in withheld.get(patient, ()) and d != patient:
                healer = d
                break
        if not healer:
            ruler = ruler_of_home.get(home, "")
            if ruler:
                if ruler not in chaplains:
                    try:
                        from db import officer_missions
                        chaplains[ruler] = str(officer_missions.seat_holder(conn, ruler, "chaplain") or "")
                    except Exception:
                        chaplains[ruler] = ""
                ch = chaplains[ruler]
                if ch and ch != patient and ch not in withheld.get(patient, ()) \
                        and not plot_keep.gaoled_ids(conn, [ch], day_ord):
                    healer = ch
        if not healer:
            continue
        try:
            conditions.treat(conn, healer, patient, int(day_ord) * 1440 + 600)
            treated += 1
        except Exception as exc:
            print(f"[court_plots] off-screen treat skipped: {exc}")
    return treated


def _live_forts(conn) -> set[str]:
    """The forts the player is in (his idle engine runs the physician there): the live bubble and where he stands."""
    live: set[str] = set()
    try:
        from db import drama_engine
        live.add(str(drama_engine.BUBBLE_FORT.get("id") or ""))
        player, _ex = excluded_forts(conn)
        if player:
            from db import word
            live.add(str(word.lord_place(conn, player) or ""))
    except Exception:
        pass
    live.discard("")
    hf = _home_to_fort(conn, live)
    return {hf.get(f, f) for f in live}


def offscreen_poison_care(conn, day_ord: int) -> int:
    """One day's physician rolls for every off-screen poison victim. lifecycle_engine calls this for each day it
    replays, right BEFORE that day's conditions.daily, so a multi-day jump physicks day by day in the very order N
    one-day passes do (a jump must not resolve doom for all N days before any physician rolled). The treat rolls
    stamp doom_roll_day, so court_plots.daily_pass running the same day again is a no-op."""
    cache: dict = {}

    def world_fn():
        if "w" not in cache:
            cache["w"] = _world_rulers(conn)
        return cache["w"]

    return _daily_offscreen_poison_care(conn, world_fn, int(day_ord), _live_forts(conn))


# --------------------------------------------------------------------------
# the entrypoint
# --------------------------------------------------------------------------
def _empty() -> dict:
    return {"days": 0, "courts": 0, "started": 0, "exposed": 0, "struck": 0,
            "succeeded": 0, "abandoned": 0, "treated": 0}


def daily_pass(conn, today_ord: int, events=None) -> dict:
    """Replay each missed day (cursor GameState.court_plots_day, at most
    CATCHUP_MAX_DAYS): the poison care, then every court whose weekday it is.
    Never writes a HUD or journal line (`events` is passed on to the outcomes
    engine, which sends word by the roads)."""
    stats = _empty()
    configure(conn)
    today_ord = int(today_ord)
    row = _one(conn, "MATCH (g:GameState) RETURN coalesce(g.court_plots_day, 0)")
    if row is None:
        return stats
    last = int(row[0] or 0)
    if last >= today_ord:
        return stats
    # never stamped (0): a load, not a replay of history - run today only
    start = max(last + 1, today_ord - CATCHUP_MAX_DAYS + 1) if last > 0 else today_ord
    if last > 0 and start > last + 1:
        print(f"[court_plots] skipped {start - last - 1} days of court intrigue")
    _player, excluded = excluded_forts(conn)
    # poison care skips only the fort the lord stands in (its idle engine runs
    # the physician); his home keep while he is abroad is physicked from here
    live = _live_forts(conn)
    cache: dict = {}

    def world_fn():
        if "w" not in cache:
            cache["w"] = _world_rulers(conn)
        return cache["w"]

    for d in range(start, today_ord + 1):
        cache.clear()            # a death or a succession yesterday moves today's courts
        try:
            stats["treated"] += _daily_offscreen_poison_care(conn, world_fn, d, live)
            # the world map is stable inside one pass; read it lazily (a quiet
            # week with nothing scheduled still pays the same few queries)
            world = world_fn()
            # reloaded every simulated day: a strike or a counterplay yesterday moved the finance state
            try:
                from db import finance_engine
                raw = finance_engine._load_state(conn)
                fin_state = raw if isinstance(raw, dict) else {}
            except Exception:
                fin_state = {}
            _run_scheduled_courts(conn, world, excluded, fin_state, d, events, stats)
        except Exception as exc:
            import traceback
            print(f"[court_plots] day {d} failed: {exc}")
            traceback.print_exc()
        conn.execute("MATCH (g:GameState) SET g.court_plots_day = $d", {"d": d})
        stats["days"] += 1
    return stats
