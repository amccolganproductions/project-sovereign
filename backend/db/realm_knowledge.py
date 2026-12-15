"""
realm_knowledge.py - what a viewer may know of a realm's FIGURES (Realm
Statecraft wave 2, plan section 2.1).

THE LAW. A ruler's figures (his army, his treasury, his true strength) are not
the lord's to read off a screen. Three tiers, per TITLE, for a viewer:

    UNKNOWN (0)  nothing but heraldry: the name, the title, the hierarchy,
                 the wars, the SHAPE of the house.
    KNOWN   (1)  bands: "a fair host", "lean coffers" - words, never numbers.
    REAL    (2)  the figures themselves (hosts stay bands even here, the
                 war_api header law).

tier = max(natural, earned, report):

  natural REAL   his own titles and every de facto vassal under them.
  natural KNOWN  a realm whose counties BORDER his; any realm in his de jure
                 duchy; his liege (the whole chain up); any ruler he HAS_MET
                 (all that ruler's titles); and two or three "spice" realms
                 the merchant trains that touch his counties name to him.
  earned         record_known(viewer, tid, until_day): an embassy, later.
  report         record_report(viewer, tid, day, figures): a dated snapshot.
                 REAL for REPORT_DAYS, then KNOWN ("an old report"). The
                 figures are the snapshot - a later read shows the report's
                 numbers, not live ones.

ONE GATE: figures_tier(conn, viewer, cid) - the tier at which `viewer` may see
the figures of the ruler `cid` (the tier of his TOP title), REAL for a soul
who rules nothing (non-rulers are unchanged). Every endpoint and prompt that
carries a ruler's figures asks it; band_of / figure_words speak the answer.

THE STORE. GameState.knowledge_state (a JSON STRING, DEFAULT ''), this module
its ONE writer. Compact on purpose - ids and day numbers only:

    {"v": 1, "p": {viewer: {"k": {tid: until_day},
                            "r": {tid: [day, {figures}]},
                            "t": {tid: [day, until_day, {trade picture}]},
                            "x": {tid: [[day, about_cid, kind, deed_id]]},
                            "i": {attacker_top: {intent entry}},
                            "pv": {"k": {tid: prov}, "r": {tid: prov}}}}}

"t" is the EMBASSY's official trade picture of the realm (scarcity v2.8): WORDS
(good ids, a food band) and no numbers, a report of a date that lapses with the
embassy's KNOWN. "x" is the spymaster's SECRETS from that court (the same
mission as an "r" report): ids only; the secret itself is a Deed the lord now
knows (deeds.learn), which is where the dossier reads it.

WRITES ARE POST-COMMIT. Never call record_known / record_report inside a
transaction that can roll back: Kuzu wedges a row whose >1.5 KB STRING update
is rolled back (memory: kuzu-rollback-wedges-big-string). The column is made
by ensure_schema (guarded by has_column, never by a speculative query: a
failed statement inside a txn rolls the txn back - the 10-13 birth-doctor
lesson) and ensure_schema is DDL, so it too never runs inside a transaction.

"i" is what the viewer has learned of a ruler's war PREPARATION (war-ambition
section 4, Epic C6): one entry per attacker top, at a level - 'rumour' (he is
arming), 'signs' (and what shows of it, aim unknown), 'sure' (target, cause,
stage) - dated by when it was SEEN and when it REACHED the viewer, and lapsing
INTENT_DAYS after it reached him. Written ONLY by record_intent, which the
carriers pipeline (db/carriers.py) calls on delivery - never before word has
reached him. "pv" is the PROVENANCE of a known / report entry (who saw it, who
brought it, how, and the two days), kept apart so "k" and "r" keep their shape.

The viewer is a parameter so wave 3 can add AI viewers; the natural rules are
pure functions of the graph, and the stored half is already keyed by viewer.
"""
import json
import time
import zlib

from db import death_engine as de
from db import outfit_store

UNKNOWN, KNOWN, REAL = 0, 1, 2
TIER_WORDS = {UNKNOWN: "unknown", KNOWN: "known", REAL: "real"}

REPORT_DAYS = 360            # a report is REAL this long, then KNOWN
INTENT_DAYS = 90             # what is known of a war in the making lapses after this
INTENT_LEVELS = ("rumour", "signs", "sure")
_INTENT_RANK = {"rumour": 1, "signs": 2, "sure": 3}
_INTENT_STAGE_WORDS = {"chest": "gathering", "host": "gathering",
                       "friends": "gathering", "ready": "ready",
                       "gathering": "gathering"}
SPICE_MIN, SPICE_MAX = 2, 3  # merchant-train partners that read as KNOWN
_COLUMN = "knowledge_state"


# --------------------------------------------------------------- tiny helpers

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


def today_ord(conn):
    row = _one(conn, "MATCH (g:GameState) RETURN g.current_date")
    return row[0].toordinal() if row and row[0] else 0


def player_id(conn):
    row = _one(conn, "MATCH (p:Character) WHERE 'Player' IN p.roles "
                     "RETURN p.id ORDER BY p.id")
    return row[0] if row else None


# --------------------------------------------------------------------- store

def ensure_schema(conn):
    """DDL: never inside a transaction. Guarded by has_column, not by a
    speculative query."""
    if conn.__dict__.get("_sov_ddl_realm_knowledge"):
        return
    if not outfit_store.has_column(conn, "GameState", _COLUMN):
        conn.execute(f"ALTER TABLE GameState ADD {_COLUMN} STRING DEFAULT ''")
    conn.__dict__["_sov_ddl_realm_knowledge"] = True


def _load(conn):
    if not outfit_store.has_column(conn, "GameState", _COLUMN):
        return {"v": 1, "p": {}}
    row = _one(conn, f"MATCH (g:GameState) RETURN g.{_COLUMN}")
    st = {}
    if row and row[0]:
        try:
            st = json.loads(row[0])
        except (TypeError, ValueError):
            st = {}
    if not isinstance(st, dict):
        st = {}
    if not isinstance(st.get("p"), dict):
        st["p"] = {}
    st["v"] = 1
    return st


def _save(conn, st):
    ensure_schema(conn)
    conn.execute(f"MATCH (g:GameState) SET g.{_COLUMN} = $s",
                 {"s": json.dumps(st, separators=(",", ":"), sort_keys=True)})
    invalidate()


def _viewer_slot(st, viewer):
    slot = st["p"].get(viewer)
    if not isinstance(slot, dict):
        slot = st["p"][viewer] = {}
    if not isinstance(slot.get("k"), dict):
        slot["k"] = {}
    if not isinstance(slot.get("r"), dict):
        slot["r"] = {}
    if not isinstance(slot.get("t"), dict):
        slot["t"] = {}
    if not isinstance(slot.get("x"), dict):
        slot["x"] = {}
    if not isinstance(slot.get("i"), dict):
        slot["i"] = {}
    if not isinstance(slot.get("pv"), dict):
        slot["pv"] = {}
    for kind in ("k", "r"):
        if not isinstance(slot["pv"].get(kind), dict):
            slot["pv"][kind] = {}
    return slot


def _prov(prov):
    """A provenance dict, compact and typed: {"source_kind", "source_cid",
    "carrier" ('letter' | 'in_person' | 'direct'), "who_reached", "seen_day",
    "reached_day"} - or {} when none."""
    if not isinstance(prov, dict) or not prov:
        return {}
    out = {}
    for k in ("source_kind", "source_cid", "carrier", "who_reached"):
        out[k] = str(prov.get(k) or "")[:40]
    for k in ("seen_day", "reached_day"):
        try:
            out[k] = int(prov.get(k) or 0)
        except (TypeError, ValueError):
            out[k] = 0
    return out


def prov_of(conn, viewer, tid, kind="r"):
    """The provenance of a viewer's 'k' (known) or 'r' (report) entry on `tid`,
    or {} (an embassy's own, a natural reading, or none was recorded)."""
    st = _load(conn)
    return dict((((st["p"].get(viewer) or {}).get("pv") or {}).get(kind)
                 or {}).get(tid) or {})


def record_known(conn, viewer, tid, until_day, prov=None):
    """Earned KNOWN of `tid` through `until_day` (inclusive) - an embassy.
    A later grant never shortens an earlier one. `prov`: who brought it (see
    _prov), kept when this grant is the one that stands. POST-COMMIT only."""
    if not viewer or not tid:
        return
    st = _load(conn)
    slot = _viewer_slot(st, viewer)
    if int(until_day) >= int(slot["k"].get(tid) or 0):
        pv = _prov(prov)
        if pv:
            slot["pv"]["k"][tid] = pv
    slot["k"][tid] = max(int(until_day), int(slot["k"].get(tid) or 0))
    _save(conn, st)


def _compact_value(v, depth=0):
    """One figure, compacted: ints, short strings, rounded floats, and
    lists / dicts of those (three deep at most). Prose is the reader's job:
    the store holds numbers and ids."""
    if isinstance(v, bool):
        return int(v)
    if isinstance(v, int):
        return v
    if isinstance(v, float):
        return round(v, 3)
    if isinstance(v, str):
        return v if len(v) <= 40 else v[:40]
    if depth >= 3:
        return None
    if isinstance(v, (list, tuple)):
        return [_compact_value(x, depth + 1) for x in v][:24]
    if isinstance(v, dict):
        return {str(k): _compact_value(x, depth + 1) for k, x in v.items()}
    return None


def _compact_figures(figures):
    """Numbers, ids and short strings (nested lists allowed): the blob stays
    small."""
    out = {}
    for k, v in (figures or {}).items():
        if v is None:
            continue
        c = _compact_value(v)
        if c is not None:
            out[str(k)] = c
    return out


def record_report(conn, viewer, tid, day, figures, prov=None):
    """A dated snapshot of `tid`'s figures (a spy's report). REAL for
    REPORT_DAYS, then KNOWN. The figures are snapshot_figures(): the SAME
    snapshot the live REAL sheet is built from, so a report shows every
    field a live read would ("mil" the title's banners, "rmil" the realm's,
    "gold", "lv", "kn", "un", "co", "rn", "wb", "wa", "fs", ...), optionally
    "ratio". A newer report replaces an older one. `prov`: who brought it
    (see _prov). POST-COMMIT only."""
    if not viewer or not tid:
        return
    st = _load(conn)
    slot = _viewer_slot(st, viewer)
    old = slot["r"].get(tid)
    if old and int(old[0]) > int(day):
        return
    slot["r"][tid] = [int(day), _compact_figures(figures)]
    pv = _prov(prov)
    if pv:
        slot["pv"]["r"][tid] = pv
    else:
        slot["pv"]["r"].pop(tid, None)
    _save(conn, st)


def report_of(conn, viewer, tid, day=None):
    """{"day", "age", "fresh", "figures"} or None."""
    st = _load(conn)
    ent = ((st["p"].get(viewer) or {}).get("r") or {}).get(tid)
    if not ent:
        return None
    if day is None:
        day = today_ord(conn)
    age = int(day) - int(ent[0])
    return {"day": int(ent[0]), "age": age, "fresh": age < REPORT_DAYS,
            "figures": dict(ent[1] or {})}


def record_trade(conn, viewer, tid, day, until_day, picture):
    """The embassy's official trade picture of `tid` (trade_picture()): a
    report of `day`, readable while the embassy's KNOWN holds (`until_day`).
    A newer picture replaces an older one. POST-COMMIT only."""
    if not viewer or not tid or not isinstance(picture, dict):
        return
    st = _load(conn)
    slot = _viewer_slot(st, viewer)
    old = slot["t"].get(tid)
    if old and int(old[0]) > int(day):
        return
    slot["t"][tid] = [int(day), int(until_day), _compact_figures(picture)]
    _save(conn, st)


def trade_of(conn, viewer, tid, day=None):
    """{"day", "age", "fresh", "picture"} or None. WORDS only (good ids, a
    food band). It goes stale as a report does (`fresh` is REPORT_DAYS, then
    an old picture) and is gone when the embassy's KNOWN lapses - the same
    clock the realm's KNOWN runs on (EMBASSY_KNOWN_DAYS)."""
    st = _load(conn)
    ent = ((st["p"].get(viewer) or {}).get("t") or {}).get(tid)
    if not ent:
        return None
    if day is None:
        day = today_ord(conn)
    if int(ent[1]) < int(day):
        return None
    age = int(day) - int(ent[0])
    return {"day": int(ent[0]), "age": age, "fresh": age < REPORT_DAYS,
            "picture": dict(ent[2] or {})}


SECRETS_KEEP = 6      # secrets remembered per court (newest last)


def record_secret(conn, viewer, tid, day, about_cid, kind, deed_id):
    """A secret a spy brought home from `tid`'s court: ids only (the secret
    is the Deed `deed_id` the lord now knows - deeds.learn is its door).
    Idempotent per deed. POST-COMMIT only."""
    if not viewer or not tid or not deed_id:
        return
    st = _load(conn)
    slot = _viewer_slot(st, viewer)
    rows = [list(r) for r in (slot["x"].get(tid) or [])]
    if any(r[3] == deed_id for r in rows):
        return
    rows.append([int(day), str(about_cid or ""), str(kind or "")[:40],
                 str(deed_id)])
    slot["x"][tid] = rows[-SECRETS_KEEP:]
    _save(conn, st)


def secrets_from(conn, viewer, tid):
    """[{"day", "about_cid", "kind", "summary_key"}] - `summary_key` is the
    Deed id; the dossier of `about_cid` shows its text once it is known."""
    st = _load(conn)
    rows = ((st["p"].get(viewer) or {}).get("x") or {}).get(tid) or []
    return [{"day": int(r[0]), "about_cid": r[1], "kind": r[2],
             "summary_key": r[3]} for r in rows]


# --------------------------------------------------------- war preparation

def inspect_court_ambition(conn, attacker_top, certainty="sure", state=None):
    """What a watcher at `attacker_top`'s court may SEE of the ambition he
    nurses, at `certainty` ('sure' | 'signs' | 'rumour'). Pure: reads the war
    state (the one ambition store, war_engine), writes nothing. None when the
    realm nurses none. The caller (a spy's report, an envoy's eyes) turns the
    answer into a record_intent(...) at the same level - and the aim and the
    cause never leave a 'signs' or a 'rumour' reading.

      {"level", "target_top", "cause", "stage" ('' | 'gathering' | 'ready'),
       "signs" [sorted sign keys], "ruler"}"""
    if certainty not in _INTENT_RANK:
        certainty = "rumour"
    from db import war_engine as we
    if state is None:
        state = we._load_state(conn)
    amb = we.ambition_of(state, attacker_top)
    if not amb:
        return None
    # war_engine writes drill as a word: "none" is no sign (C6 UI: it read as
    # "their levies drill" on every report)
    signs = sorted(k for k, v in (amb.get("signs") or {}).items() if v and v != "none")
    out = {"level": certainty, "target_top": "", "cause": "", "stage": "",
           "signs": [], "ruler": str(amb.get("ruler") or "")}
    stage = _INTENT_STAGE_WORDS.get(str(amb.get("stage") or ""), "gathering")
    if certainty == "sure":
        out.update(target_top=str(amb.get("target_top") or ""),
                   cause=str(amb.get("cause") or ""), stage=stage, signs=signs)
    elif certainty == "signs":
        out.update(stage=stage, signs=signs)
    return out


def record_intent(conn, viewer, attacker_tid, level, *, reached_day,
                  seen_day=None, target_top="", stage="", cause="", signs=(),
                  source="agent", carrier_cid="", prov=None):
    """The viewer has LEARNED how far `attacker_tid` (a realm's top title) is
    preparing for war, at `level` - 'rumour' (he is arming; nothing more),
    'signs' (what shows of it: the sign keys and the stage, the AIM UNKNOWN),
    'sure' (target, cause, stage). The level decides what is kept: a rumour or
    a signs reading NEVER stores a target or a cause, whatever the caller
    passes - the aim is known only when it is sure. `reached_day`: the day the
    word reached the viewer (the entry lapses INTENT_DAYS later); `seen_day`:
    the day it was seen at the court. A weaker report does not displace a
    fresh stronger one seen within 30 days of it (the stronger keeps its level,
    aim and cause; the days and the signs refresh). `source`: 'agent' |
    'informer' | 'envoy' | 'kin' | 'road' | 'spymaster'. `prov` (the carriers'
    provenance dict) fills `source` and `carrier_cid` when given. Returns the
    stored entry, or None for a bad call. POST-COMMIT only.

    CALLED ONLY WHEN WORD HAS REACHED THE VIEWER (carriers.commit_carrier, or
    the 'road' source); nothing writes it from what a spy has merely seen."""
    if not viewer or not attacker_tid or level not in _INTENT_RANK:
        return None
    reached = int(reached_day)
    seen = int(seen_day if seen_day is not None else reached)
    if isinstance(prov, dict) and prov:
        source = str(prov.get("source_kind") or source or "agent")
        carrier_cid = str(prov.get("source_cid") or carrier_cid or "")
    sign_keys = sorted({str(x) for x in (signs or ()) if x})
    ent = {"target_top": str(target_top or ""), "level": level,
           "stage": _INTENT_STAGE_WORDS.get(str(stage or ""), ""),
           "cause": str(cause or ""), "signs": sign_keys,
           "source": str(source or "agent"),
           "carrier_cid": str(carrier_cid or ""),
           "seen_day": seen, "reached_day": reached,
           "until_day": reached + INTENT_DAYS}
    if level == "rumour":
        ent.update(target_top="", cause="", stage="", signs=[])
    elif level == "signs":
        ent.update(target_top="", cause="")
        ent["stage"] = ent["stage"] or "gathering"
    st = _load(conn)
    slot = _viewer_slot(st, viewer)
    old = slot["i"].get(attacker_tid)
    if isinstance(old, dict) and int(old.get("until_day") or 0) >= reached:
        old_rank = _INTENT_RANK.get(old.get("level"), 0)
        if old_rank > _INTENT_RANK[level] and \
                seen <= int(old.get("seen_day") or 0) + 30:
            keep = dict(old)
            keep["signs"] = sorted(set(old.get("signs") or []) | set(sign_keys))
            keep["until_day"] = max(int(old.get("until_day") or 0),
                                    ent["until_day"])
            slot["i"][attacker_tid] = ent = keep
            _save(conn, st)
            return dict(ent)
        if old_rank == _INTENT_RANK[level] and \
                seen < int(old.get("seen_day") or 0):
            return dict(old)    # an older sight of equal strength never replaces a newer
    slot["i"][attacker_tid] = ent
    _save(conn, st)
    return dict(ent)


record_ambition = record_intent     # the name the plan and C6b's callers use


def clear_intent(conn, viewer, attacker_tid, seen_day=None):
    """A fresh report taken at `seen_day` found NO ambition at `attacker_tid`:
    what the viewer held of it is gone - but only when that sight is no older
    than the entry's own (an old sight never wipes a newer one). Never cleared
    omnisciently: the carriers call it from a delivered report. True when
    something was removed. POST-COMMIT only."""
    if not viewer or not attacker_tid:
        return False
    st = _load(conn)
    slot = _viewer_slot(st, viewer)
    old = slot["i"].get(attacker_tid)
    if not isinstance(old, dict):
        return False
    if seen_day is not None and int(seen_day) < int(old.get("seen_day") or 0):
        return False
    del slot["i"][attacker_tid]
    _save(conn, st)
    return True


def intent_of(conn, viewer, attacker_tid, day=None, wars=None):
    """What the viewer knows of `attacker_tid`'s war preparation today, or
    None: absent, lapsed (`until_day`), or become open war (a preparation that
    has been declared is a war, and the wars list says so - the viewer needs
    no spy for that). A shallow copy plus "age" (days since it was SEEN) and
    "fresh" (the sight is under INTENT_DAYS old). `wars`: a pre-read
    war_engine.active_wars list, for a caller asking of many realms."""
    if not viewer or not attacker_tid:
        return None
    st = _load(conn)
    ent = ((st["p"].get(viewer) or {}).get("i") or {}).get(attacker_tid)
    if not isinstance(ent, dict):
        return None
    day = int(day if day is not None else today_ord(conn))
    if int(ent.get("until_day") or 0) < day:
        return None
    if wars is None:
        from db import war_engine as we
        wars = we.active_wars(conn)
    tgt = ent.get("target_top") or ""
    for w in wars:
        if w.get("attacker_title") == attacker_tid and (
                not tgt or w.get("defender_title") == tgt):
            return None
    out = dict(ent)
    out["signs"] = list(ent.get("signs") or [])
    out["age"] = day - int(ent.get("seen_day") or 0)
    out["fresh"] = out["age"] < INTENT_DAYS
    return out


def intents_against(conn, viewer, target_top, day=None, sv=None):
    """Every live intent the viewer holds that bears on `target_top`: a
    'sure' one aimed at it, and a 'rumour' / 'signs' one from a realm whose
    counties BORDER his (the aim is unknown, so the neighbour is the
    suspect). Sorted strongest first, then oldest sight, then attacker id.
    Each entry carries "attacker_top"."""
    if not viewer or not target_top:
        return []
    st = _load(conn)
    mine = (st["p"].get(viewer) or {}).get("i") or {}
    if not mine:
        return []
    day = int(day if day is not None else today_ord(conn))
    from db import war_engine as we
    wars = we.active_wars(conn)
    live = {}
    for a in sorted(mine):
        ent = intent_of(conn, viewer, a, day, wars=wars)
        if ent:
            live[a] = ent
    border_tops = None
    out = []
    for a, ent in live.items():
        if a == target_top:
            continue
        if ent["level"] == "sure":
            if ent["target_top"] == target_top:
                out.append(dict(ent, attacker_top=a))
            continue
        if border_tops is None:
            sv = sv or Survey(conn, viewer, day, graph_only=True)
            tc = {sv.cap[t] for t in sv.subtree(target_top) if t in sv.cap}
            from db import war_engine as _we_rk, word as _word_rk
            _bs_rk = _we_rk._borders_all(conn) if tc else None
            _lt_rk = _word_rk.loc_tree(conn) if _bs_rk is not None else None
            if _bs_rk is not None and _lt_rk is not None:
                _ty_rk = _lt_rk[2]
                nb = {y for x in tc for y in _bs_rk.get(x, ()) if _ty_rk.get(y) == "County"}
            else:
                nb = {r[0] for r in _rows(
                    conn, "MATCH (x:LocationNode)-[:BORDERS]-(y:LocationNode) "
                          "WHERE x.id IN $c AND y.type = 'County' "
                          "RETURN DISTINCT y.id", {"c": sorted(tc)})} if tc else set()
            border_tops = {sv.realm_top(sv.loc_title[loc]) for loc in nb
                           if loc in sv.loc_title} - {target_top}
        if sv.realm_top(a) in border_tops or a in border_tops:
            out.append(dict(ent, attacker_top=a))
    out.sort(key=lambda e: (-_INTENT_RANK[e["level"]], e["seen_day"],
                            e["attacker_top"]))
    return out


# -------------------------------------------------------------------- survey

class Survey:
    """Every title's tier for one viewer on one day - one pass over the
    graph (a handful of queries), so a list of rulers costs the same as one.

    .tier(tid)           UNKNOWN / KNOWN / REAL
    .why(tid)            the strongest reason, a word (for the Rulers window)
    .live(tid)           True when his figures may be read LIVE for a ratio:
                         the viewer's own titles, his de facto vassals, and
                         his liege (the plan's REAL-for-the-ratio set)
    .report(tid)         the FRESH report made on THIS title, or None (never
                         the top's snapshot handed down to a vassal title)
    .top_title(cid)      the highest title cid holds (None = rules nothing)
    """

    def __init__(self, conn, viewer, day=None, state=None, graph_only=False):
        self.conn = conn
        self.viewer = viewer
        self.day = today_ord(conn) if day is None else int(day)
        self._load_graph()
        self._tiers = {}
        self._why = {}
        self._live = set()
        self._reports = {}
        # graph_only: the realm's shape (holder, held, liege, _kids, chain_up,
        # subtree) without the viewer's tiers - for a daily caller that never
        # reads tier()/why()/live()/report() (station_meetings.run), which
        # would otherwise pay the borders, the met set, the merchant spice and
        # the spy store every day for nothing.
        if not graph_only:
            self._compute(state)

    # -- graph ------------------------------------------------------------
    def _load_graph(self):
        conn = self.conn
        self.tier_name = {r[0]: r[1] for r in _rows(
            conn, "MATCH (t:TitleNode) RETURN t.id, t.tier")}
        self.liege = {r[0]: r[1] for r in _rows(
            conn, "MATCH (a:TitleNode)-[:DE_FACTO_VASSAL_OF]->(b:TitleNode) "
                  "RETURN a.id, b.id")}
        self.dj_liege = {r[0]: r[1] for r in _rows(
            conn, "MATCH (a:TitleNode)-[:DE_JURE_VASSAL_OF]->(b:TitleNode) "
                  "RETURN a.id, b.id")}
        self.holder = {}
        self.held = {}
        for tid, cid in sorted(_rows(
                conn, "MATCH (c:Character)-[:HOLDS_TITLE]->(t:TitleNode) "
                      f"WHERE {de.alive('c')} RETURN t.id, c.id")):
            self.holder.setdefault(tid, cid)
            self.held.setdefault(cid, []).append(tid)
        self.cap = {}        # Count title -> county loc
        self.loc_title = {}  # county loc -> Count title
        for tid, loc in sorted(_rows(
                conn, "MATCH (t:TitleNode)-[:CAPITAL_LOCATION]->"
                      "(l:LocationNode) WHERE t.tier = 'Count' "
                      "RETURN t.id, l.id")):
            self.cap[tid] = loc
            self.loc_title.setdefault(loc, tid)
        self._kids = {}
        for a, b in self.liege.items():
            self._kids.setdefault(b, []).append(a)

    def chain_up(self, tid):
        """tid's de facto lieges, nearest first (not tid itself)."""
        out, seen, cur = [], {tid}, tid
        while cur in self.liege and len(out) < 8:
            cur = self.liege[cur]
            if cur in seen:
                break
            seen.add(cur)
            out.append(cur)
        return out

    def realm_top(self, tid):
        up = self.chain_up(tid)
        return up[-1] if up else tid

    def subtree(self, tid):
        """tid and every de facto vassal beneath him."""
        out, stack = set(), [tid]
        while stack:
            t = stack.pop()
            if t in out:
                continue
            out.add(t)
            stack.extend(self._kids.get(t, ()))
        return out

    def dj_duchy(self, tid):
        cur, seen = tid, set()
        while cur and cur not in seen:
            seen.add(cur)
            if self.tier_name.get(cur) == "Duke":
                return cur
            cur = self.dj_liege.get(cur)
        return None

    def top_title(self, cid):
        tids = self.held.get(cid) or []
        if not tids:
            return None
        return sorted(tids, key=lambda t: (
            -de.TIER_ORDER.get(self.tier_name.get(t, ""), 0), t))[0]

    # -- the tiers --------------------------------------------------------
    def _mark(self, tid, tier, why):
        if tid not in self.tier_name:
            return
        if tier > self._tiers.get(tid, UNKNOWN):
            self._tiers[tid] = tier
            self._why[tid] = why

    def _spice(self, mine_counties, real):
        """Two or three realms the merchant trains touching the viewer's
        counties connect him to, picked by a keyed dice (replay-safe)."""
        if not mine_counties:
            return []
        from db import merchant_travel
        partners = set()
        # Spice ADDS knowledge: a partner the borders, the liege chain, the
        # duchy or a meeting already made KNOWN is not a pick.
        for j in merchant_travel._live(merchant_travel._journeys(self.conn)):
            cg = j.get("cargo") or {}
            ends = (cg.get("origin_county"), cg.get("dest_county"))
            if not any(e in mine_counties for e in ends):
                continue
            for e in ends:
                if e and e not in mine_counties:
                    t = self.loc_title.get(e)
                    if t:
                        top = self.realm_top(t)
                        if top not in real                                 and self._tiers.get(top, UNKNOWN) < KNOWN:
                            partners.add(top)
        if not partners:
            return []
        n = SPICE_MIN + (1 if h01(f"spice|{self.viewer}|count") >= 0.5 else 0)
        ranked = sorted(partners,
                        key=lambda t: (h01(f"spice|{self.viewer}|{t}"), t))
        return ranked[:min(SPICE_MAX, n)]

    def _compute(self, state):
        conn, viewer = self.conn, self.viewer
        vt = list(self.held.get(viewer) or [])
        real = set()
        for t in vt:
            real |= self.subtree(t)
        for t in real:
            self._mark(t, REAL, "own" if t in vt else "vassal")
            self._live.add(t)
        # his liege, the whole chain up
        for t in vt:
            for up in self.chain_up(t):
                self._mark(up, KNOWN, "liege")
                self._live.add(up)
        # bordering realms: any county of theirs touching one of ours
        mine_counties = {self.cap[t] for t in real if t in self.cap}
        if mine_counties:
            nbrs = {r[0] for r in _rows(
                conn, "MATCH (x:LocationNode)-[:BORDERS]-(y:LocationNode) "
                      "WHERE x.id IN $mine AND y.type = 'County' "
                      "RETURN DISTINCT y.id",
                {"mine": sorted(mine_counties)})}
            for loc in sorted(nbrs - mine_counties):
                t = self.loc_title.get(loc)
                if t:
                    self._mark(t, KNOWN, "border")
                    for up in self.chain_up(t):
                        self._mark(up, KNOWN, "border")
        # his de jure duchy
        duchies = {self.dj_duchy(t) for t in vt} - {None}
        if duchies:
            for t in sorted(self.tier_name):
                if self.dj_duchy(t) in duchies:
                    self._mark(t, KNOWN, "jure")
        # anyone he has met
        if viewer:
            met = {r[0] for r in _rows(
                conn, "MATCH (v:Character {id: $v})-[:HAS_MET]-(o:Character) "
                      "RETURN DISTINCT o.id", {"v": viewer})}
            for cid in sorted(met):
                for t in self.held.get(cid) or ():
                    self._mark(t, KNOWN, "met")
        # spice
        for t in self._spice(mine_counties, real):
            self._mark(t, KNOWN, "spice")
        # earned + reports
        st = state if state is not None else _load(conn)
        slot = (st.get("p") or {}).get(viewer) or {}
        for t, until in sorted((slot.get("k") or {}).items()):
            if int(until) >= self.day:
                self._mark(t, KNOWN, "embassy")
        for t, ent in sorted((slot.get("r") or {}).items()):
            age = self.day - int(ent[0])
            if age < REPORT_DAYS:
                # A report covers the title it was made on - and only that
                # title's numbers. The realm under it is KNOWN (the spy
                # learned the shape of the house), never the top's figures.
                self._mark(t, REAL, "report")
                self._reports[t] = {"day": int(ent[0]), "age": age,
                                    "figures": dict(ent[1] or {})}
                for v in sorted(self.subtree(t) - {t}):
                    self._mark(v, KNOWN, "report")
            else:
                self._mark(t, KNOWN, "old_report")

    # -- reads ------------------------------------------------------------
    def tier(self, tid):
        return self._tiers.get(tid, UNKNOWN)

    def why(self, tid):
        return self._why.get(tid, "")

    def live(self, tid):
        return tid in self._live

    def report(self, tid):
        return self._reports.get(tid)

    def ratio_source(self, tid):
        """Where a strength RATIO against `tid` may come from for this
        viewer: "live" (his own, his vassals, his liege), "report" (a fresh
        dated one), "band" (KNOWN: the counsel band's midpoint), "none"."""
        if self.live(tid):
            return "live"
        if tid in self._reports:
            return "report"
        if self.tier(tid) >= KNOWN:
            return "band"
        return "none"


def survey(conn, viewer, day=None):
    return Survey(conn, viewer, day)


# A hot endpoint (the room poll, a dialogue turn) must not walk the graph on
# every call. One remembered Survey per (conn, viewer, day), good for a few
# seconds and dropped by every record_* write and by invalidate(). Titles that
# change hands lag by at most CACHE_SECONDS on screen - the war engine and the
# probes read uncached (survey / tier_of).
CACHE_SECONDS = 8.0
_CACHE = {"key": None, "at": 0.0, "sv": None}


def invalidate():
    _CACHE["key"] = None
    _CACHE["sv"] = None


def survey_cached(conn, viewer, day=None):
    d = today_ord(conn) if day is None else int(day)
    key = (id(conn), viewer, d)
    now = time.monotonic()
    if _CACHE["key"] == key and now - _CACHE["at"] < CACHE_SECONDS:
        return _CACHE["sv"]
    sv = Survey(conn, viewer, d)
    _CACHE.update(key=key, at=now, sv=sv)
    return sv


def tier_of(conn, viewer, tid, day=None):
    """The viewer's tier for one title."""
    return Survey(conn, viewer, day).tier(tid)


def tiers_for(conn, viewer, tids, day=None):
    """{tid: tier} for many titles at once (one pass, not N)."""
    sv = Survey(conn, viewer, day)
    return {t: sv.tier(t) for t in tids}


# --------------------------------------------------------------- the one gate

def figures_tiers(conn, viewer, cids, day=None):
    """{cid: tier at which `viewer` may see that soul's FIGURES}. A soul who
    rules nothing, and the viewer himself, are REAL (non-rulers unchanged).
    A ruler reads at the tier of his TOP title. One pass for the lot - and no
    graph load at all when none of them rules."""
    cids = [c for c in dict.fromkeys(cids or []) if c]
    out = {c: REAL for c in cids}
    others = [c for c in cids if c != viewer]
    if not others:
        return out
    ruling = {r[0] for r in _rows(
        conn, "MATCH (c:Character)-[:HOLDS_TITLE]->(t:TitleNode) "
              f"WHERE c.id IN $ids AND {de.alive('c')} RETURN DISTINCT c.id",
        {"ids": others})}
    if not ruling:
        return out
    sv = survey_cached(conn, viewer, day)
    for c in ruling:
        top = sv.top_title(c)
        out[c] = sv.tier(top) if top else REAL
    return out


def figures_tier(conn, viewer, cid, day=None):
    """The tier at which `viewer` may see the figures of ruler `cid`."""
    if not cid:
        return REAL
    return figures_tiers(conn, viewer, [cid], day).get(cid, REAL)


def is_ruler(conn, cid):
    row = _one(conn, "MATCH (c:Character {id: $c})-[:HOLDS_TITLE]->"
                     "(t:TitleNode) RETURN t.id", {"c": cid})
    return row is not None


# --------------------------------------------------------------------- bands

# Army: banners on the scale the war ledger counts in (a county ~70, a duchy
# a few hundred, a crown more). Floors, high to low.
ARMY_BANDS = [
    (1000, "a mighty host"),
    (400, "a great host"),
    (120, "a fair host"),
    (40, "a small levy"),
    (1, "a handful of spears"),
    (0, "no host to speak of"),
]


def band_of(value, kind):
    """The KNOWN-tier band WORD for a figure. kind: "army" (banners),
    "wealth" (a person's purse, pence) or "treasury" (a realm's coffers,
    pence). Hosts are bands even at REAL (war_api header law)."""
    try:
        v = max(0, int(value or 0))
    except (TypeError, ValueError):
        v = 0
    if kind == "army":
        for floor, word in ARMY_BANDS:
            if v >= floor:
                return word
        return ARMY_BANDS[-1][1]
    from db import finance_model
    return finance_model.money_phrase(
        v, scale="treasury" if kind == "treasury" else "purse")


def figure_words(tier, gold=None, military=None, gold_kind="wealth"):
    """(gold_word, army_word) a viewer at `tier` may be given instead of the
    figures: bands at KNOWN, None (hidden) at UNKNOWN. At REAL the caller
    uses the figures themselves."""
    if tier >= REAL:
        return None, None
    if tier == KNOWN:
        return (band_of(gold, gold_kind) if gold is not None else None,
                band_of(military, "army") if military is not None else None)
    return None, None


# ------------------------------------------------------------------ snapshot

FAITH_SAMPLE = 200


def folk_faith(conn, county):
    """A SAMPLE of the county's named souls' FOLLOWS_RELIGION (faith is an
    EDGE; the people blob has none; a placeholder is a named soul with a
    faith edge too, and most of a county's folk are placeholders): ->
    {"n", "shares": [(rid, name, frac)], "fervour": int} or None. Walks
    CONTAINS one to three hops down (the form religion.county_faith uses;
    never *0..)."""
    if not county:
        return None
    ids, frontier = {county}, [county]
    for _hop in range(3):
        kids = [r[0] for r in _rows(
            conn, "MATCH (p:LocationNode)-[:CONTAINS]->(l:LocationNode) "
                  "WHERE p.id IN $ids RETURN DISTINCT l.id ORDER BY l.id",
            {"ids": frontier})]
        kids = [k for k in kids if k not in ids]
        if not kids:
            break
        ids.update(kids)
        frontier = kids
    rows = _rows(
        conn, "MATCH (c:Character)-[:LOCATED_IN]->(l:LocationNode) "
              f"WHERE l.id IN $ids AND {de.alive('c')} "
              "MATCH (c)-[:FOLLOWS_RELIGION]->(r:ReligionNode) "
              "RETURN c.id, r.id, r.name ORDER BY c.id "
              f"LIMIT {FAITH_SAMPLE}", {"ids": sorted(ids)})
    if not rows:
        return None
    tally, names = {}, {}
    for _c, rid, rname in rows:
        tally[rid] = tally.get(rid, 0) + 1
        names[rid] = rname
    n = len(rows)
    ranked = sorted(tally, key=lambda r: (-tally[r], r))
    from db import religion
    return {"n": n,
            "shares": [(r, names[r], tally[r] / n) for r in ranked],
            "fervour": int(religion._fervor_of(conn, ranked[0]))}


def _realm_mil(conn, tid):
    """The whole realm's banners: the title's military_strength plus every
    de facto vassal under it (the sum the war ledger's strength() reads)."""
    seen, frontier, total = {tid}, [tid], 0
    for _hop in range(8):
        rows = _rows(conn, "MATCH (t:TitleNode) WHERE t.id IN $ids "
                           "RETURN t.id, coalesce(t.military_strength, 0)",
                     {"ids": sorted(frontier)})
        total += sum(int(r[1] or 0) for r in rows)
        kids = [r[0] for r in _rows(
            conn, "MATCH (a:TitleNode)-[:DE_FACTO_VASSAL_OF]->(b:TitleNode) "
                  "WHERE b.id IN $ids RETURN a.id ORDER BY a.id",
            {"ids": sorted(frontier)})]
        frontier = [k for k in kids if k not in seen]
        if not frontier:
            break
        seen.update(frontier)
    return total


def holder_mil(conn, tid, sv=None):
    """The banners a ruler of `tid` commands in person: military_strength summed over
    EVERY title his holder holds (a duke holds his duchy and seat county, a king three
    titles; the troops sit on whichever node the levy was stamped). `tid` alone when
    vacant. ONE rule for the spy's report (snapshot_figures) and the known sheet
    (rulers_api.build_sheet), so the two agree."""
    ids = [tid]
    if sv is not None:
        cid = sv.holder.get(tid)
        if cid:
            ids = sorted(sv.held.get(cid) or [tid])
    else:
        r = _one(conn, "MATCH (c:Character)-[:HOLDS_TITLE]->(t:TitleNode {id: $t}) "
                       "RETURN c.id", {"t": tid})
        if r:
            ids = [x[0] for x in _rows(
                conn, "MATCH (c:Character {id: $c})-[:HOLDS_TITLE]->(t:TitleNode) "
                      "RETURN t.id ORDER BY t.id", {"c": r[0]})] or [tid]
    if tid not in ids:
        ids.append(tid)
    rows = _rows(conn, "MATCH (t:TitleNode) WHERE t.id IN $ids "
                       "RETURN t.id, coalesce(t.military_strength, 0)",
                 {"ids": sorted(ids)})
    return sum(int(r[1] or 0) for r in rows)


def seat_count_title(conn, sv, tid, county):
    """The Count TitleNode whose capital is the seat `county` of `tid` (tid itself when
    it is a Count title). The unrest ledger is keyed by Count title ids, so a duke's or
    king's unrest is his seat county's. None when unknown."""
    if sv is not None:
        if tid in sv.cap:
            return tid
        return sv.loc_title.get(county) if county else None
    r = _one(conn, "MATCH (t:TitleNode {id: $t}) RETURN t.tier", {"t": tid})
    if r and r[0] == "Count":
        return tid
    if not county:
        return None
    r = _one(conn, "MATCH (t:TitleNode)-[:CAPITAL_LOCATION]->(l:LocationNode {id: $l}) "
                   "WHERE t.tier = 'Count' RETURN t.id ORDER BY t.id", {"l": county})
    return r[0] if r else None


def snapshot_figures(conn, tid, sv=None):
    """THE figures of a realm title, read from its own stores NOW: one
    builder for the live REAL sheet (rulers_api) and for every dated report
    (a spy's, a tortured man's). Compact on purpose - numbers, ids and
    short names; the prose (money words, dates, work and faith names) is the
    reader's. Hosts are not shown as counts: "mil" / "rmil" feed the BAND
    words and the war ledger's ratio, nothing prints them.

        mil    the title's own banners        rmil  the whole realm's banners
        gold   the treasury (pence)           lv    the seat county's levy pool
        kn     the retinue (knights)          un    unrest
        co     [[id, kind, name, size, drill]]  the hired companies
        rn     [day, net]                     the last month's ledger
        wb     [[work key, condition]]        the seat county's works built
        wa     the work under way (key)
        fs     [[religion id, pct]]           the seat county's folk, largest
        fn / fv  the faith sample size / the leading faith's fervour
        sm     the seat county's stores in MONTHS of food (scarcity v2.8: the
               spy's hidden picture, in numbers)
        pr     [[good, price]] the seat county's short goods and its towns'
               craved goods, at what they cost there now
        dt     [status, 1 if a project loan] the realm's debt status
               (npc_debt: solvent / indebted / bankrupt) - ruler records only"""
    from db import finance_engine as fe, finance_military as fmil
    from db import finance_works as fw, manpower
    trow = _one(conn, "MATCH (t:TitleNode {id: $t}) RETURN t.tier, "
                      "coalesce(t.military_strength, 0), coalesce(t.gold, 0)",
                {"t": tid})
    tier = (trow[0] if trow else "") or "Count"
    mil = holder_mil(conn, tid, sv)
    gold = int(trow[2]) if trow else 0
    fstate = fe._load_state(conn)
    mst = manpower.load_state(conn)
    if sv is not None and tid in sv.cap:
        county = sv.cap[tid]
    else:
        county = manpower.county_of_title(conn, tid)
    men = int(fmil.company_men(fstate, tid) or 0)
    snap = {"mil": mil, "rmil": _realm_mil(conn, tid), "gold": gold}
    if county:
        try:
            snap["lv"] = int(manpower.view(conn, mst, county, men)["levy_pool"])
        except Exception as exc:
            print(f"[knowledge] levy pool skipped for {tid}: {exc}")
    snap["co"] = [[c.get("id") or "", c.get("kind") or "", c.get("name") or "",
                   int(c.get("size") or 0), int(c.get("drill") or 0)]
                  for c in fmil._companies(fstate, tid)]
    snap["kn"] = int(fmil.military_of(fstate, tid, tier).get("retinue") or 0)
    # unrest is keyed by the COUNT title id: a duke's or king's is his seat county's
    seat_ctid = seat_count_title(conn, sv, tid, county) or tid
    snap["un"] = int((fstate.get("unrest") or {}).get(seat_ctid, 0))
    lr = _one(conn, "MATCH (l:LedgerNode {title_id: $t, kind: 'month'}) "
                    "RETURN l.day, l.net ORDER BY l.day DESC", {"t": tid})
    if lr:
        snap["rn"] = [int(lr[0]), int(lr[1])]
    if sv is not None:
        cap_county = sv.cap.get(tid)
    else:
        r = _one(conn, "MATCH (t:TitleNode {id: $t})-[:CAPITAL_LOCATION]->"
                       "(l:LocationNode) WHERE t.tier = 'Count' RETURN l.id",
                 {"t": tid})
        cap_county = r[0] if r else None
    # works are the County LocationNode's: a duke's or king's are his seat county's
    cap_county = cap_county or county
    snap["wb"], snap["wa"] = [], ""
    if cap_county:
        try:
            w = fw.works_of(fw._county_blob(conn, cap_county))
            snap["wb"] = sorted([k, int(v.get("condition", 100))]
                                for k, v in w["built"].items() if k in fw.WORKS)
            act = w.get("active")
            if act and act.get("key") in fw.WORKS:
                snap["wa"] = act["key"]
        except Exception as exc:
            print(f"[knowledge] works skipped for {tid}: {exc}")
    folk = folk_faith(conn, county)
    if folk:
        snap["fs"] = [[r, int(round(f * 100))] for r, _n, f in folk["shares"]][:6]
        snap["fn"] = folk["n"]
        snap["fv"] = folk["fervour"]
    # The hidden picture (scarcity v2.8): stores, prices, debts. Each guarded: a
    # report is worth having without them.
    try:
        snap.update(_hidden_trade_figures(conn, county or cap_county, tid, fstate))
    except Exception as exc:
        print(f"[knowledge] trade figures skipped for {tid}: {exc}")
    return snap


# ----------------------------------------------------------- the trade picture

TRADE_TOP = 3          # goods named in each list of the embassy's picture (scarcity v2.8)
DEAR_MULT = 1.5        # "dear" = priced at this many times the base price or more
PRICES_SHORT = 4       # the spy's price list: the seat's short goods ...
PRICES_CRAVED = 3      # ... and its towns' craved goods
WEEKS_PER_MONTH = 52.0 / 12.0


def _hidden_trade_figures(conn, county, tid, fstate):
    """{"sm", "pr", "dt"} of the seat `county` and the ruler record of `tid` (see
    snapshot_figures). Pure reads; econ_state is loaded, never saved."""
    from db import econ, econ_catalog as ec, npc_debt
    out = {}
    st = econ.load(conn)
    rec = (st.get("counties") or {}).get(county) if county else None
    if isinstance(rec, dict):
        total, _arms, _sea = econ._county_meta(st, county)
        need_wk = float(total) * ec.WEEKLY_NEED_PER_PERSON
        if need_wk > 0:
            weeks = ec.food_pd(rec.get("stock") or {}) / need_wk
            out["sm"] = round(weeks / WEEKS_PER_MONTH, 1)
        goods = list(econ.wanted_goods(st, county))[:PRICES_SHORT]
        for g in econ.named_wants_of(rec)[:PRICES_CRAVED]:
            if g not in goods:
                goods.append(g)
        out["pr"] = [[g, int(econ.price_d(st, county, g))] for g in goods]
    out["dt"] = [npc_debt.status_of(fstate, tid),
                 1 if npc_debt.project_loan_of(fstate, tid) else 0]
    return out


def realm_counties(conn, tid, sv=None):
    """The county locations of the realm under `tid` (the title and every de facto
    vassal), sorted."""
    sv = sv or Survey(conn, "", graph_only=True)
    return sorted(sv.cap[t] for t in sv.subtree(tid) if t in sv.cap)


def mine_counties(conn, viewer_id):
    """The county LocationNode ids of `viewer_id`'s own realm: every title he
    holds and every de facto vassal beneath them (set[str])."""
    if not viewer_id:
        return set()
    # Only the reads it needs (towns-m2m6 F6: the Survey graph load was five whole-graph scans per
    # settlement payload): the viewer's own titles, the de facto edges, the titles that won their
    # independence, and the capitals of the realm's Count titles.
    held = [r[0] for r in _rows(
        conn, "MATCH (c:Character {id: $v})-[:HOLDS_TITLE]->(t:TitleNode) "
              f"WHERE {de.alive('c')} RETURN t.id ORDER BY t.id", {"v": viewer_id})]
    if not held:
        return set()
    # F24: a breakaway vassal is NOT his lord's realm. The raw DE_FACTO edge is re-created from
    # de jure at every boot (schema.py, independent_since), so independence is the stamp, read
    # the way lieges.title_liege reads it.
    free = {r[0] for r in _rows(
        conn, "MATCH (t:TitleNode) WHERE coalesce(t.independent_since, 0) > 0 RETURN t.id")}
    kids = {}
    for a, b in _rows(conn, "MATCH (a:TitleNode)-[:DE_FACTO_VASSAL_OF]->(b:TitleNode) "
                            "RETURN a.id, b.id"):
        if a not in free:
            kids.setdefault(b, []).append(a)
    real, stack = set(), list(held)
    while stack:
        t = stack.pop()
        if t in real:
            continue
        real.add(t)
        stack.extend(kids.get(t, ()))
    return {r[0] for r in _rows(
        conn, "MATCH (t:TitleNode)-[:CAPITAL_LOCATION]->(l:LocationNode) "
              "WHERE t.tier = 'Count' AND t.id IN $ids RETURN l.id", {"ids": sorted(real)})}


def trade_picture(conn, tid, sv=None, st=None):
    """THE OFFICIAL PICTURE of a realm's trade, in WORDS (scarcity v2.8, the
    chancellor's embassy): which goods its counties hold in glut, which they
    lack and pay dear for, what its towns crave, how its barns stand. Good ids
    and a food band; never a count, a price or a stock. Ranked by how many of
    the realm's counties say it (ties by id), so one rich county does not stand
    for the realm.

        {"gluts": [good], "lacks": [good], "craves": [good], "barns": band,
         "n": counties read}"""
    from db import econ, econ_catalog as ec
    st = st if st is not None else econ.load(conn)
    glut, lack, crave, bands = {}, {}, {}, {}
    n = 0
    for cid in realm_counties(conn, tid, sv):
        rec = (st.get("counties") or {}).get(cid)
        if not isinstance(rec, dict):
            continue
        n += 1
        for g in econ.surplus_goods(st, cid):
            glut[g] = glut.get(g, 0) + 1
        for g in econ.wanted_goods(st, cid):
            if econ.price_d(st, cid, g) >= DEAR_MULT * ec.good_base_d(g):
                lack[g] = lack.get(g, 0) + 1
        for g in econ.named_wants_of(rec):
            crave[g] = crave.get(g, 0) + 1
        b = rec.get("band") or econ.band_of(st, cid)
        bands[b] = bands.get(b, 0) + 1

    def top(d):
        return [g for g, _c in sorted(d.items(), key=lambda kv: (-kv[1], kv[0]))][:TRADE_TOP]
    # the modal band; a tie goes to the worse one (the barns are only as full as the lean say)
    order = {b: i for i, b in enumerate(ec.FOOD_BANDS)}
    barns = (sorted(bands, key=lambda b: (-bands[b], -order.get(b, 0)))[0]
             if bands else "")
    return {"gluts": top(glut), "lacks": top(lack), "craves": top(crave),
            "barns": barns, "n": n}
