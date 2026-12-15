"""
war_probe.py — headless probe for the war ledger (war epic M0/M1).

Run via run_probe.ps1 war_probe.py (copies the ACTIVE world to a throwaway dir and
points SOVEREIGN_WORLD_DIR at the copy — the live world is never touched).

Sections:
  A. schema idempotency
  B. casus belli validity matrix (live-world fixtures, synthesized edges)
  C. declaration determinism (same world, same span, twice)
  D. pacing envelope (SOVEREIGN_PROBE_YEARS, default 5)
  E. peace-term edge scripts, per op (incl. holy settlement + reserved slot)
  F. instrument legality (war starts on delivery, not on sealing)
  G. news latency (3-day maturity, pin-once, journal dedup)
  H. catch-up equivalence (120 daily passes == one 120-day jump)
  I. succession claims (passed-over heirs nurse pretensions)

The restore helper resets EVERYTHING the ledger can touch — titles, gold,
vassalage, faiths, fervor, heirs, claims, wars, truces, events — the
drama_probe lesson: equivalence tests that reset less than everything
compare pollution, not behavior.
"""
import json
import os
import sys
import datetime

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.dirname(HERE))
os.environ.setdefault("SOVEREIGN_NO_LLM", "1")

import kuzu  # noqa: E402
from db import world_paths  # noqa: E402

PASS = 0
FAIL = 0

# Every section, in the order main() runs them.
ALL_SECTIONS = "ABCDEFGHIJKMNOPVWXYZQRTUSL0"

# What each shard runs when run_probes splits this probe
# (SOVEREIGN_PROBE_SHARD="k/n", 1-based). Balanced by the seconds each
# section took ALONE on its own world copy, measured 2026-09-22 — ~360 s per
# group under 8-way load, against ~475 s for the whole probe run serially.
# J MUST STAY IN THE SAME GROUP AS K: section K consumes the state section J
# returns. S MUST STAY WITH L: both land real deaths in the copy, and the
# canonical order in main() runs them last. A shard's letters are only a
# set — main() still runs them in its own canonical order.
# 2026-10-13: the decade (0) got its own shard when the AI war rate was restored
# (the decade and section D both fight ~2 wars a year now; together they ran
# past the 1200 s ceiling).
SHARD_GROUPS = ("WTHUGO", "XRCQZM", "DEYIFB", "SLPVJKNA", "0")


def check(label, ok, detail=""):
    global PASS, FAIL
    if ok:
        PASS += 1
        print(f"  ok    {label}")
    else:
        FAIL += 1
        print(f"  FAIL  {label}  {detail}")


def _rows(conn, q, p=None):
    res = conn.execute(q, p or {})
    out = []
    while res.has_next():
        out.append(res.get_next())
    return out


def _one(conn, q, p=None):
    r = _rows(conn, q, p)
    return r[0] if r else None


# ---------------------------------------------------------------------------
# Snapshot / restore of the entire war-touchable surface
# ---------------------------------------------------------------------------

def world_snapshot(conn):
    snap = {}
    snap["titles"] = _rows(conn, "MATCH (t:TitleNode) RETURN t.id, "
                                 "coalesce(t.gold, 0), "
                                 "coalesce(t.military_strength, 0), "
                                 "t.succession_law")
    snap["holds"] = _rows(conn, "MATCH (c:Character)-[:HOLDS_TITLE]->"
                                "(t:TitleNode) RETURN c.id, t.id")
    snap["heirs"] = _rows(conn, "MATCH (c:Character)-[h:HEIR_TO]->"
                                "(t:TitleNode) RETURN c.id, t.id, "
                                "h.line_of_succession")
    snap["dfv"] = _rows(conn, "MATCH (a:TitleNode)-[:DE_FACTO_VASSAL_OF]->"
                              "(b:TitleNode) RETURN a.id, b.id")
    snap["state_rel"] = _rows(conn, "MATCH (t:TitleNode)-[:STATE_RELIGION]->"
                                    "(r:ReligionNode) RETURN t.id, r.id")
    snap["fervor"] = _rows(conn, "MATCH (r:ReligionNode) RETURN r.id, "
                                 "coalesce(r.fervor, 50)")
    snap["claims"] = _rows(conn, "MATCH (c:Character)-[cl:CLAIM_ON]->"
                                 "(t:TitleNode) RETURN c.id, t.id, cl.kind, "
                                 "cl.since_day, cl.expires_day")
    gs = _one(conn, "MATCH (g:GameState) RETURN g.current_date, "
                    "g.current_time, coalesce(g.war_state, ''), "
                    "coalesce(g.religion_state, ''), "
                    "coalesce(g.journeys, '')")
    snap["gs"] = gs
    # A war teaches its commanders (Character.martial) and writes deeds (the
    # declared-war deed, battle deeds): both survive a restore that does not
    # know them, and the second of two "identical" runs then fights with
    # better generals and a longer ledger.
    snap["martial"] = _rows(conn, "MATCH (c:Character) RETURN c.id, c.martial")
    # Knights II: a battle also writes the knight's own record (K7: battles
    # survived, the last battle applied - a replay is a no-op against it; an
    # Old Wound in physical_traits) and his lance (K3/K4). Unrestored, the
    # second "identical" run meets knights who have already seen its battles.
    snap["knight_soul"] = _rows(
        conn, "MATCH (c:Character) RETURN c.id, coalesce(c.battles, 0), "
              "coalesce(c.last_battle, ''), coalesce(c.lance_men, -1), "
              "c.physical_traits")
    snap["regard"] = {
        rel: {(r[0], r[1]): r[2] for r in _rows(
            conn, f"MATCH (a:Character)-[o:{rel}]->(b:Character) "
                  "RETURN a.id, b.id, o.score")}
        for rel in ("OPINION_OF", "TRUST_OF")}
    snap["where"] = {r[0]: r[1] for r in _rows(
        conn, "MATCH (c:Character)-[:LOCATED_IN]->(l:LocationNode) "
              "RETURN c.id, l.id")}
    snap["deeds"] = [r[0] for r in _rows(conn, "MATCH (d:Deed) RETURN d.id")]
    # The people (casualties, month keys) ride a GameState blob the wars
    # change once the AI fights at its restored rate: a restore that leaves
    # run 1's casualties in place makes run 2 start from different men.
    try:
        mrow = _one(conn, "MATCH (g:GameState) RETURN g.manpower_state")
        snap["manpower"] = mrow[0] if mrow else None
    except Exception:
        snap["manpower"] = None
    try:
        frow = _one(conn, "MATCH (g:GameState) RETURN coalesce(g.finance_state, '')")
        snap["finance"] = frow[0] if frow else None
    except Exception:
        snap["finance"] = None
    try:
        lrow = _one(conn, "MATCH (g:GameState) RETURN coalesce(g.last_trip, '')")
        snap["last_trip"] = lrow[0] if lrow else None
    except Exception:
        snap["last_trip"] = None
    try:
        erow = _one(conn, "MATCH (g:GameState) RETURN coalesce(g.econ_state, '')")
        snap["econ"] = erow[0] if erow else None
    except Exception:
        snap["econ"] = None
    # M6: the field touches the player himself — snapshot his row, his
    # whereabouts, and every opinion/trust edge touching him, so fixtures
    # that wound/glorify/capture him compare behavior, not pollution.
    prow = _one(conn, "MATCH (p:Character) WHERE 'Player' IN p.roles "
                      "RETURN p.id, coalesce(p.health, 100), "
                      "coalesce(p.piety, 50), coalesce(p.stress, 0), "
                      "p.physical_traits LIMIT 1")
    snap["player"] = tuple(prow) if prow else None
    if prow:
        pid = prow[0]
        loc = _one(conn, "MATCH (p:Character {id: $p})-[:LOCATED_IN]->"
                         "(n:LocationNode) RETURN n.id", {"p": pid})
        snap["ploc"] = loc[0] if loc else None
        snap["pop"] = _rows(conn, "MATCH (a:Character)-[o:OPINION_OF]->"
                                  "(b:Character) WHERE a.id = $p OR "
                                  "b.id = $p RETURN a.id, b.id, o.score",
                            {"p": pid})
        snap["ptrust"] = _rows(conn, "MATCH (a:Character)-[t:TRUST_OF]->"
                                     "(b:Character) WHERE a.id = $p OR "
                                     "b.id = $p RETURN a.id, b.id, t.score",
                               {"p": pid})
    return snap


def world_restore(conn, snap):
    # wars, truces, prisoners, occupations, events — wiped outright
    _rows(conn, "MATCH (:Character)-[r:KNOWS_RUMOR]->(e:EventNode) "
                "WHERE e.type = 'war_event' DELETE r")
    _rows(conn, "MATCH (e:EventNode) WHERE e.type = 'war_event' DELETE e")
    # sealed instruments are war-born letters — they die with the wars here
    _rows(conn, "MATCH (i:ItemNode)-[r:ITEM_AT]->(:LocationNode) "
                "WHERE i.id STARTS WITH 'ltr_' AND "
                "i.blob CONTAINS '\"instrument\"' DELETE r")
    _rows(conn, "MATCH (:Character)-[r:OWNS_ITEM]->(i:ItemNode) "
                "WHERE i.id STARTS WITH 'ltr_' AND "
                "i.blob CONTAINS '\"instrument\"' DELETE r")
    _rows(conn, "MATCH (i:ItemNode) WHERE i.id STARTS WITH 'ltr_' AND "
                "i.blob CONTAINS '\"instrument\"' DELETE i")
    # a raid's loot is a KEYED purse transfer (purse.transfer key=): its
    # LedgerNode id is the crash-replay guard, so a ledger row left by run 1
    # makes run 2 of the "same" war carry nothing home (H: daily vs jump)
    _rows(conn, "MATCH (l:LedgerNode) WHERE l.id CONTAINS '|raid_loot|' DELETE l")
    _rows(conn, "MATCH (w:WarNode) DELETE w")
    _rows(conn, "MATCH (h:HostNode) DELETE h")
    _rows(conn, "MATCH (:TitleNode)-[r:TRUCE_WITH]->(:TitleNode) DELETE r")
    _rows(conn, "MATCH (:TitleNode)-[r:OCCUPIED_BY]->(:TitleNode) DELETE r")
    _rows(conn, "MATCH (:Character)-[r:PRISONER_OF]->(:TitleNode) DELETE r")
    _rows(conn, "MATCH (:Character)-[r:CLAIM_ON]->(:TitleNode) DELETE r")
    for cid, tid, kind, since, exp in snap["claims"]:
        conn.execute("MATCH (c:Character {id: $c}), (t:TitleNode {id: $t}) "
                     "CREATE (c)-[:CLAIM_ON {kind: $k, since_day: $s, "
                     "expires_day: $e}]->(t)",
                     {"c": cid, "t": tid, "k": kind, "s": since, "e": exp})

    for tid, gold, mil, law in snap["titles"]:
        conn.execute("MATCH (t:TitleNode {id: $t}) SET t.gold = $g, "
                     "t.military_strength = $m, t.succession_law = $l",
                     {"t": tid, "g": gold, "m": mil, "l": law})

    _rows(conn, "MATCH (:Character)-[r:HOLDS_TITLE]->(:TitleNode) DELETE r")
    for cid, tid in snap["holds"]:
        conn.execute("MATCH (c:Character {id: $c}), (t:TitleNode {id: $t}) "
                     "CREATE (c)-[:HOLDS_TITLE]->(t)", {"c": cid, "t": tid})

    _rows(conn, "MATCH (:Character)-[r:HEIR_TO]->(:TitleNode) DELETE r")
    for cid, tid, rank in snap["heirs"]:
        conn.execute("MATCH (c:Character {id: $c}), (t:TitleNode {id: $t}) "
                     "CREATE (c)-[:HEIR_TO {line_of_succession: $r}]->(t)",
                     {"c": cid, "t": tid, "r": rank})

    _rows(conn, "MATCH (:TitleNode)-[r:DE_FACTO_VASSAL_OF]->(:TitleNode) "
                "DELETE r")
    for a, b in snap["dfv"]:
        conn.execute("MATCH (a:TitleNode {id: $a}), (b:TitleNode {id: $b}) "
                     "CREATE (a)-[:DE_FACTO_VASSAL_OF]->(b)",
                     {"a": a, "b": b})

    _rows(conn, "MATCH (:TitleNode)-[r:STATE_RELIGION]->(:ReligionNode) "
                "DELETE r")
    for tid, rid in snap["state_rel"]:
        conn.execute("MATCH (t:TitleNode {id: $t}), (r:ReligionNode {id: $r}) "
                     "CREATE (t)-[:STATE_RELIGION]->(r)",
                     {"t": tid, "r": rid})

    for rid, f in snap["fervor"]:
        conn.execute("MATCH (r:ReligionNode {id: $r}) SET r.fervor = $f",
                     {"r": rid, "f": f})

    if "martial" in snap:
        for cid, mv in snap["martial"]:
            if mv is not None:
                conn.execute("MATCH (c:Character {id: $c}) WHERE c.martial <> $m "
                             "SET c.martial = $m", {"c": cid, "m": mv})
        for cid, nb, lb, lm, pt in snap.get("knight_soul", []):
            conn.execute(
                "MATCH (c:Character {id: $c}) WHERE coalesce(c.battles, 0) <> $nb "
                "OR coalesce(c.last_battle, '') <> $lb "
                "OR coalesce(c.lance_men, -1) <> $lm "
                "SET c.battles = $nb, c.last_battle = $lb, c.lance_men = $lm",
                {"c": cid, "nb": int(nb or 0), "lb": lb or "", "lm": int(lm)})
            conn.execute("MATCH (c:Character {id: $c}) SET c.physical_traits = $p",
                         {"c": cid, "p": list(pt or [])})
        for rel, was in snap.get("regard", {}).items():
            now = {(r[0], r[1]): r[2] for r in _rows(
                conn, f"MATCH (a:Character)-[o:{rel}]->(b:Character) "
                      "RETURN a.id, b.id, o.score")}
            for (a_id, b_id), sc in now.items():
                if (a_id, b_id) not in was:
                    conn.execute(f"MATCH (a:Character {{id: $a}})-[o:{rel}]->"
                                 "(b:Character {id: $b}) DELETE o",
                                 {"a": a_id, "b": b_id})
                elif sc != was[(a_id, b_id)]:
                    conn.execute(f"MATCH (a:Character {{id: $a}})-[o:{rel}]->"
                                 "(b:Character {id: $b}) SET o.score = $s",
                                 {"a": a_id, "b": b_id,
                                  "s": was[(a_id, b_id)]})
        nowwhere = {r[0]: r[1] for r in _rows(
            conn, "MATCH (c:Character)-[:LOCATED_IN]->(l:LocationNode) "
                  "RETURN c.id, l.id")}
        for cid, lid in snap.get("where", {}).items():
            if nowwhere.get(cid) != lid:
                conn.execute("MATCH (c:Character {id: $c})-[r:LOCATED_IN]->"
                             "(:LocationNode) DELETE r", {"c": cid})
                conn.execute("MATCH (c:Character {id: $c}), (l:LocationNode "
                             "{id: $l}) CREATE (c)-[:LOCATED_IN]->(l)",
                             {"c": cid, "l": lid})
        keep = set(snap["deeds"])
        for (did,) in _rows(conn, "MATCH (d:Deed) RETURN d.id"):
            if did not in keep:
                conn.execute("MATCH (d:Deed {id: $d}) DETACH DELETE d", {"d": did})
    if "manpower" in snap:
        try:
            conn.execute("MATCH (g:GameState) SET g.manpower_state = $s",
                         {"s": snap["manpower"] or ""})
        except Exception:
            pass   # a world older than the people has no such column
    if snap.get("finance") is not None:
        try:
            conn.execute("MATCH (g:GameState) SET g.finance_state = $s",
                         {"s": snap["finance"] or ""})
        except Exception:
            pass
    if snap.get("last_trip") is not None:
        try:
            conn.execute("MATCH (g:GameState) SET g.last_trip = $s",
                         {"s": snap["last_trip"] or ""})
        except Exception:
            pass
    if snap.get("econ") is not None:
        try:
            conn.execute("MATCH (g:GameState) SET g.econ_state = $s",
                         {"s": snap["econ"] or ""})
            conn.__dict__.pop("_sov_econ_raw", None)
        except Exception:
            pass
    d, t, ws, rs, jn = snap["gs"]
    # Strip any M6 live-session keys from the restored war_state — a
    # crashed playtest can leave one in the live save, and every fixture
    # must start from a clean field regardless of the source world.
    try:
        wsb = json.loads(ws or "{}")
        for key in ("field", "field_prep", "captivity", "leaguer"):
            wsb.pop(key, None)
        ws = json.dumps(wsb)
    except Exception:
        pass
    conn.execute("MATCH (g:GameState) SET g.current_date = $d, "
                 "g.current_time = $t, g.war_state = $w, "
                 "g.religion_state = $r, g.journeys = $j",
                 {"d": d, "t": t, "w": ws, "r": rs, "j": jn})
    try:
        conn.execute("MATCH (g:GameState) SET g.pending_deaths = ''")
    except Exception:
        pass
    # M6: un-wound, un-kill, re-home, and un-remember the player; field
    # memories and field-born opinion/trust edges die with the fixture.
    try:
        conn.execute("MATCH (g:GameState) SET g.game_over = false, "
                     "g.game_over_payload = ''")
    except Exception:
        pass
    if snap.get("player"):
        pid, hp, piety, stress, ptraits = snap["player"]
        try:
            conn.execute("MATCH (p:Character {id: $p}) SET p.health = $h, "
                         "p.piety = $pi, p.stress = $st, "
                         "p.physical_traits = $tr, p.is_dead = false",
                         {"p": pid, "h": hp, "pi": piety, "st": stress,
                          "tr": list(ptraits or [])})
        except Exception:
            pass
        if snap.get("ploc"):
            _rows(conn, f"MATCH (p:Character {{id: '{pid}'}})-"
                        "[r:LOCATED_IN]->(:LocationNode) DELETE r")
            conn.execute("MATCH (p:Character {id: $p}), "
                         "(l:LocationNode {id: $l}) "
                         "CREATE (p)-[:LOCATED_IN]->(l)",
                         {"p": pid, "l": snap["ploc"]})
        _rows(conn, "MATCH (a:Character)-[o:OPINION_OF]->(b:Character) "
                    "WHERE a.id = $p OR b.id = $p DELETE o", {"p": pid})
        for a, b, s in snap.get("pop") or []:
            conn.execute("MATCH (a:Character {id: $a}), "
                         "(b:Character {id: $b}) "
                         "CREATE (a)-[:OPINION_OF {score: $s}]->(b)",
                         {"a": a, "b": b, "s": s})
        _rows(conn, "MATCH (a:Character)-[t:TRUST_OF]->(b:Character) "
                    "WHERE a.id = $p OR b.id = $p DELETE t", {"p": pid})
        for a, b, s in snap.get("ptrust") or []:
            conn.execute("MATCH (a:Character {id: $a}), "
                         "(b:Character {id: $b}) "
                         "CREATE (a)-[:TRUST_OF {score: $s}]->(b)",
                         {"a": a, "b": b, "s": s})
    mem_gate = ("(m.id STARTS WITH 'mem_j_' OR "
                "m.id STARTS WITH 'mem_field_') AND "
                "(m.id CONTAINS 'field' OR m.id CONTAINS 'captivity' "
                "OR m.id CONTAINS 'summons')")
    _rows(conn, "MATCH (:Character)-[r:HAS_MEMORY]->(m:MemoryNode) "
                f"WHERE {mem_gate} DELETE r")
    _rows(conn, "MATCH (m:MemoryNode)-[r:ABOUT_CHARACTER]->(:Character) "
                f"WHERE {mem_gate} DELETE r")
    _rows(conn, "MATCH (m:MemoryNode)-[r:OCCURRED_AT]->(:LocationNode) "
                f"WHERE {mem_gate} DELETE r")
    _rows(conn, f"MATCH (m:MemoryNode) WHERE {mem_gate} DELETE m")
    # try/except-safe columns the excommunication fixture may have touched
    try:
        conn.execute("MATCH (c:Character) WHERE coalesce(c.excommunicated, "
                     "false) = true SET c.excommunicated = false")
    except Exception:
        pass


def war_fingerprint(conn):
    """Everything the ledger can have changed, as one comparable structure."""
    fp = {}
    fp["wars"] = sorted(map(tuple, _rows(
        conn, "MATCH (w:WarNode) RETURN w.id, w.status, w.outcome, w.score, "
              "w.started_day, w.ended_day, w.detail")))
    fp["hosts"] = sorted(map(tuple, _rows(
        conn, "MATCH (h:HostNode) RETURN h.id, h.side, h.banners, h.state, "
              "h.contributions, h.detail, h.levy, h.knights")))
    fp["prisoners"] = sorted(map(tuple, _rows(
        conn, "MATCH (c:Character)-[p:PRISONER_OF]->(t:TitleNode) "
              "RETURN c.id, t.id, p.war_id, p.ransom")))
    row = _one(conn, "MATCH (g:GameState) RETURN "
                     "coalesce(g.pending_deaths, ''), "
                     "coalesce(g.journeys, '')")
    fp["pending"] = row[0] if row else ""
    fp["journeys"] = row[1] if row else ""
    fp["truces"] = sorted(map(tuple, _rows(
        conn, "MATCH (a:TitleNode)-[tr:TRUCE_WITH]->(b:TitleNode) "
              "RETURN a.id, b.id, tr.until_day, tr.war_id")))
    fp["gold"] = sorted(map(tuple, _rows(
        conn, "MATCH (t:TitleNode) RETURN t.id, coalesce(t.gold, 0), "
              "coalesce(t.military_strength, 0)")))
    fp["dfv"] = sorted(map(tuple, _rows(
        conn, "MATCH (a:TitleNode)-[:DE_FACTO_VASSAL_OF]->(b:TitleNode) "
              "RETURN a.id, b.id")))
    fp["srel"] = sorted(map(tuple, _rows(
        conn, "MATCH (t:TitleNode)-[:STATE_RELIGION]->(r:ReligionNode) "
              "RETURN t.id, r.id")))
    fp["fervor"] = sorted(map(tuple, _rows(
        conn, "MATCH (r:ReligionNode) RETURN r.id, coalesce(r.fervor, 50)")))
    fp["events"] = sorted(r[0] for r in _rows(
        conn, "MATCH (e:EventNode) WHERE e.type = 'war_event' RETURN e.id"))
    fp["occ"] = sorted(map(tuple, _rows(
        conn, "MATCH (a:TitleNode)-[o:OCCUPIED_BY]->(b:TitleNode) "
              "RETURN a.id, b.id, o.war_id, o.since_day")))
    fp["holds"] = sorted(map(tuple, _rows(
        conn, "MATCH (c:Character)-[:HOLDS_TITLE]->(t:TitleNode) "
              "RETURN c.id, t.id")))
    row = _one(conn, "MATCH (g:GameState) RETURN coalesce(g.war_state, ''), "
                     "coalesce(g.religion_state, '')")
    fp["blobs"] = tuple(row) if row else ("", "")
    return fp


def _fp_diff(fpA, fpB):
    """First differing bucket + row of two war fingerprints — check detail."""
    for k in sorted(set(fpA) | set(fpB)):
        a, b = fpA.get(k), fpB.get(k)
        if a == b:
            continue
        if isinstance(a, list) and isinstance(b, list):
            for ra, rb in zip(a, b):
                if ra != rb:
                    return f"{k}: {str(ra)[:200]} != {str(rb)[:200]}"
            return f"{k}: lengths {len(a)} vs {len(b)}"
        return f"{k}: {str(a)[:200]} != {str(b)[:200]}"
    return ""


def _today(conn):
    row = _one(conn, "MATCH (g:GameState) RETURN g.current_date")
    return row[0].toordinal() if row and row[0] else datetime.date(1066, 1, 1).toordinal()


def _live_pairs(we, conn, ctx):
    """Cross-realm evaluator pairs with real men on both sides. The live
    world carries baked-in probe pollution (a zero-strength 'Duchy of
    Probemark', probe_dyn_* ids) that sorts first — fixtures must never
    marry it."""
    evs = [e for e in we._evaluators(conn)
           if not e.startswith("probe_") and ctx.strength(e) > 0]
    return sorted((a, b) for a in evs for b in evs
                  if a != b and ctx.realm_top(a) != ctx.realm_top(b))


def _init_cursor(conn, we, d0):
    """Common initialized state: cursor parked at d0 so daily-vs-jump runs
    replay the identical day range."""
    we.daily_pass(conn, d0, [])


# ---------------------------------------------------------------------------
# Sections
# ---------------------------------------------------------------------------

def section_a(conn, we):
    print("A. schema idempotency")
    we._configured["done"] = False
    we.configure(conn)
    we._configured["done"] = False
    we.configure(conn)   # twice — every DDL must be try/except-safe
    ok = True
    for q in ("MATCH (w:WarNode) RETURN count(w)",
              "MATCH (h:HostNode) RETURN count(h)"):
        try:
            _rows(conn, q)
        except Exception as exc:
            ok = False
            check("war tables queryable", False, str(exc))
    check("configure() is idempotent", ok)
    row = _one(conn, "MATCH (g:GameState) RETURN g.war_state")
    check("GameState.war_state column exists", row is not None)


def section_b(conn, we, wc):
    print("B. casus belli validity matrix")
    d0 = _today(conn)
    ctx = we.WarContext(conn, d0)
    evs = we._evaluators(conn)
    check("world has >= 2 evaluator titles (kings+dukes)", len(evs) >= 2,
          f"found {len(evs)}")
    if len(evs) < 2:
        return

    # -- border raid: some cross-realm evaluator pair must share a border
    pair = None
    for a in evs:
        for b in evs:
            if a == b or ctx.realm_top(a) == ctx.realm_top(b):
                continue
            if wc.CBS["cb_border_raid"]["valid"](conn, ctx, a, b):
                pair = (a, b)
                break
        if pair:
            break
    check("cb_border_raid finds a bordering cross-realm pair", pair is not None)

    # -- de jure: synthesize a mismatch, then look for it
    mismatch_checked = False
    for a in evs:
        dj = ctx.de_jure_subtree(a)
        counties = [t for t in dj if t != a]
        others = [e for e in evs if ctx.realm_top(e) != ctx.realm_top(a)]
        if not counties or not others:
            continue
        stray, new_liege = sorted(counties)[0], sorted(others)[0]
        old = _one(conn, "MATCH (t:TitleNode {id: $t})-"
                         "[:DE_FACTO_VASSAL_OF]->(l:TitleNode) RETURN l.id",
                   {"t": stray})
        if not old:
            continue
        conn.execute("MATCH (t:TitleNode {id: $t})-[r:DE_FACTO_VASSAL_OF]->"
                     "(:TitleNode) DELETE r", {"t": stray})
        conn.execute("MATCH (t:TitleNode {id: $t}), (l:TitleNode {id: $l}) "
                     "CREATE (t)-[:DE_FACTO_VASSAL_OF]->(l)",
                     {"t": stray, "l": new_liege})
        ctx2 = we.WarContext(conn, d0)
        opening = wc.CBS["cb_de_jure"]["valid"](
            conn, ctx2, a, ctx2.realm_top(new_liege))
        check("cb_de_jure sees a synthesized de-facto mismatch",
              bool(opening) and opening[0]["goal_title"] == stray,
              str(opening))
        # put it back
        conn.execute("MATCH (t:TitleNode {id: $t})-[r:DE_FACTO_VASSAL_OF]->"
                     "(:TitleNode) DELETE r", {"t": stray})
        conn.execute("MATCH (t:TitleNode {id: $t}), (l:TitleNode {id: $l}) "
                     "CREATE (t)-[:DE_FACTO_VASSAL_OF]->(l)",
                     {"t": stray, "l": old[0]})
        mismatch_checked = True
        break
    if not mismatch_checked:
        check("cb_de_jure fixture (skipped: no candidate)", True)

    # -- succession claim
    a, b = None, None
    for x in evs:
        for y in evs:
            if x != y and ctx.realm_top(x) != ctx.realm_top(y):
                a, b = x, y
                break
        if a:
            break
    if a and ctx.ruler_of(a):
        claimant = ctx.ruler_of(a)
        conn.execute("MATCH (c:Character {id: $c}), (t:TitleNode {id: $t}) "
                     "CREATE (c)-[:CLAIM_ON {kind: 'succession', "
                     "since_day: $d, expires_day: $e}]->(t)",
                     {"c": claimant, "t": b, "d": d0, "e": d0 + 3650})
        ctx3 = we.WarContext(conn, d0)
        opening = wc.CBS["cb_succession"]["valid"](conn, ctx3, a, b)
        check("cb_succession honors a live claim", bool(opening))
        ctx4 = we.WarContext(conn, d0 + 4000)
        opening = wc.CBS["cb_succession"]["valid"](conn, ctx4, a, b)
        check("cb_succession ignores an expired claim", not opening)
        conn.execute("MATCH (c:Character {id: $c})-[r:CLAIM_ON]->"
                     "(t:TitleNode {id: $t}) DELETE r",
                     {"c": claimant, "t": b})

    # -- excommunication (same-church pair, flag on the defender's ruler)
    same_faith = None
    for x in evs:
        for y in evs:
            if x == y or ctx.realm_top(x) == ctx.realm_top(y):
                continue
            if ctx.faith_of(x) and ctx.faith_of(x) == ctx.faith_of(y):
                same_faith = (x, y)
                break
        if same_faith:
            break
    if same_faith:
        x, y = same_faith
        ruler_y = ctx.ruler_of(y)
        try:
            conn.execute("MATCH (c:Character {id: $c}) "
                         "SET c.excommunicated = true", {"c": ruler_y})
            ctx5 = we.WarContext(conn, d0)
            opening = wc.CBS["cb_excommunicated"]["valid"](conn, ctx5, x, y)
            check("cb_excommunicated fires on a cast-out ruler", bool(opening))
            conn.execute("MATCH (c:Character {id: $c}) "
                         "SET c.excommunicated = false", {"c": ruler_y})
        except Exception:
            check("cb_excommunicated fixture (skipped: pre-M13 world)", True)
    else:
        check("cb_excommunicated fixture (skipped: no same-faith pair)", True)

    # -- holy war (hot fervor + hostile tolerance)
    from db import religion_catalog as rc
    holy_pair = None
    for x in evs:
        for y in evs:
            if x == y or ctx.realm_top(x) == ctx.realm_top(y):
                continue
            fx, fy = ctx.faith_of(x), ctx.faith_of(y)
            if fx and fy and fx != fy:
                try:
                    if rc.tolerance(fx, fy) <= wc.TOL_HOSTILE \
                            and not (rc.get(fx).get("legacy") or rc.get(fx).get("secret_only")):
                        holy_pair = (x, y, fx)
                        break
                except Exception:
                    continue
        if holy_pair:
            break
    if holy_pair:
        x, y, fx = holy_pair
        old_f = _one(conn, "MATCH (r:ReligionNode {id: $r}) "
                           "RETURN coalesce(r.fervor, 50)", {"r": fx})[0]
        conn.execute("MATCH (r:ReligionNode {id: $r}) SET r.fervor = 40",
                     {"r": fx})
        ctx6 = we.WarContext(conn, d0)
        check("cb_holy_war stays cold below the fervor gate",
              not wc.CBS["cb_holy_war"]["valid"](conn, ctx6, x, y))
        conn.execute("MATCH (r:ReligionNode {id: $r}) SET r.fervor = 90",
                     {"r": fx})
        ctx7 = we.WarContext(conn, d0)
        check("cb_holy_war fires at white heat vs a hostile faith",
              bool(wc.CBS["cb_holy_war"]["valid"](conn, ctx7, x, y)))
        conn.execute("MATCH (r:ReligionNode {id: $r}) SET r.fervor = $f",
                     {"r": fx, "f": old_f})
    else:
        check("cb_holy_war fixture (skipped: no hostile faith pair)", True)


def section_c(conn, we, snap):
    print("C. declaration determinism (150 days, twice)")
    d0 = _today(conn)
    fps = []
    for run in (1, 2):
        world_restore(conn, snap)
        we._configured["done"] = False
        _init_cursor(conn, we, d0)
        for d in range(d0 + 1, d0 + 151):
            we.daily_pass(conn, d, [])
            if (d - d0) % 50 == 0:
                print(f"    run {run}: day {d - d0}/150", flush=True)
        fps.append(war_fingerprint(conn))
    check("two identical runs leave identical worlds", fps[0] == fps[1],
          _fp_diff(fps[0], fps[1]))
    world_restore(conn, snap)


def _fp_diff(a, b):
    for k in a:
        if a[k] != b[k]:
            extra = ""
            if isinstance(a[k], list) and isinstance(b[k], list):
                only_a = [r for r in a[k] if r not in b[k]][:2]
                only_b = [r for r in b[k] if r not in a[k]][:2]
                extra = f"\n  only first: {str(only_a)[:700]}\n  only second: {str(only_b)[:700]}"
            return f"first divergence: {k}{extra}"
    return ""


def section_d(conn, we, snap):
    years = int(os.environ.get("SOVEREIGN_PROBE_YEARS", "5"))
    print(f"D. pacing envelope ({years} years)")
    d0 = _today(conn)
    world_restore(conn, snap)
    we._configured["done"] = False
    _init_cursor(conn, we, d0)
    span = years * 365
    # chunked forward march (the SOVEREIGN_PROBE_YEARS discipline)
    d = d0
    chunk = 0
    while d < d0 + span:
        d = min(d + 30, d0 + span)
        we.daily_pass(conn, d, [])
        chunk += 1
        if chunk % 6 == 0:
            print(f"    ~{(d - d0) // 30} months in", flush=True)
    wars = _rows(conn, "MATCH (w:WarNode) RETURN w.id, w.status, "
                       "w.started_day, w.ended_day, w.outcome")
    n = len(wars)
    per_year = n / max(1, years)
    print(f"    {n} wars in {years} years ({per_year:.1f}/yr)")
    check("the world goes to war at all", n >= 1)
    check("pacing within envelope (<= 8/yr)", per_year <= 8.0,
          f"{per_year:.1f}/yr")
    # concurrency from intervals
    events = []
    for _id, status, sd, ed, _o in wars:
        end = int(ed) if ed else d0 + span + 1
        events.append((int(sd), 1))
        events.append((end, -1))
    live = peak = 0
    for _t, delta in sorted(events):
        live += delta
        peak = max(peak, live)
    check("concurrency never beats the cap", peak <= we.MAX_CONCURRENT_WARS,
          f"peak {peak}")
    ended = [w for w in wars if w[1] == "ended"]
    if ended:
        truces = _rows(conn, "MATCH (:TitleNode)-[tr:TRUCE_WITH]->"
                             "(:TitleNode) RETURN tr.war_id")
        truce_wars = {t[0] for t in truces}
        check("every ended war minted a truce",
              all(w[0] in truce_wars for w in ended))
        check("every ended war carries an outcome",
              all(w[4] in ("attacker", "defender", "white") for w in ended))
    neg = _rows(conn, "MATCH (t:TitleNode) WHERE t.gold < 0 RETURN t.id")
    check("no treasury below zero", not neg, str(neg[:3]))
    world_restore(conn, snap)


# ---------------------------------------------------------------------------
# 0. The simulated-decade pacing gate (Realm Statecraft 1.0)
# ---------------------------------------------------------------------------
# Section D's band is a short march with a loose "<= 8/yr" ceiling, and section
# W's band test is closed form (it never fights a battle or makes a peace).
# Neither can see a change to HOW WARS END. This section marches the real daily
# pass for a decade and measures every war that both began and ended in the
# window, then holds the figures to a stored baseline (war_pacing_baseline.json,
# measured on bb81b6d, before the priced-peace / contact / host-orders work).
# The engine is keyed-dice deterministic: the same world gives the same decade,
# so the bands below guard against DRIFT, not against sampling noise.
# To re-certify after a DELIBERATE pacing change, run this section with
# SOVEREIGN_PACING_WRITE_BASELINE=1 (it rewrites the file instead of checking).
PACING_BASELINE_FILE = os.path.join(HERE, "war_pacing_baseline.json")
PACING_YEARS = int(os.environ.get("SOVEREIGN_PACING_YEARS", "10"))
PACING_STRIDE_DAYS = int(os.environ.get("SOVEREIGN_PACING_STRIDE", "30"))
PACING_REL_BAND = 0.15       # mean_days, wars_per_year: +-15 % of baseline
PACING_ABS_BAND = 0.15       # shares: +-0.15 absolute
# SOVEREIGN_PACING_NOREFILL=1 switches the people's monthly step off (the
# pre-refill figures, for comparison only; never baseline them)
PACING_REFILL = os.environ.get("SOVEREIGN_PACING_NOREFILL") != "1"
# "old" = FATIGUE_WHITE_MAX_SCORE = 20: a comparison run, only with
# SOVEREIGN_COHORT_COMPARE=1 (it doubles the cohort's wall clock)
COHORT_VARIANTS = (("new", "old") if os.environ.get("SOVEREIGN_COHORT_COMPARE") == "1"
                   else ("new",))
COHORT_N = int(os.environ.get("SOVEREIGN_COHORT_N", "16"))
COHORT_TICK_DAYS = 7                 # one declaration attempt a week
COHORT_TAIL_DAYS = 3 * 365           # cap after the last declaration
COHORT_SHARE_FLOOR = 0.10            # cohort shares: +-max(0.10, 1/sqrt(n))
COHORT_TRIES_PER_TICK = 60           # valid() probes per declaration attempt


def _end_kind(w):
    """How a finished war ended, read from the ledger after the fact.
    attacker_win / defender_win: a side took the war (score capitulation, or
    the other host wiped out); white_fatigue: the drawn-war timeout;
    white_wipe: both hosts dead the same week; yielded: the ultimatum was
    granted unfought."""
    _id, _st, sd, ed, outcome, score, detail = w[:7]
    age = int(ed) - int(sd)
    try:
        det = json.loads(detail or "{}")
    except Exception:
        det = {}
    if outcome == "white":
        # age alone tells the two apart: a wipe-out is a young war, the
        # fatigue timeout needs the war to have dragged (the |score| window
        # moved 20 -> 36 with priced peace, so it cannot be part of the test)
        return "white_fatigue" if age > 100 else "white_wipe"
    if det.get("ultimatum") and not det.get("battle") and int(score) == 0:
        return "yielded"
    return "attacker_win" if outcome == "attacker" else "defender_win"


def _will_run_pacing():
    """Does THIS process run section 0? main() must know before it opens the
    world, to keep a pristine copy of it (see pacing_world_copy)."""
    sections_env = os.environ.get("SOVEREIGN_WAR_PROBE_SECTIONS")
    shard_env = os.environ.get("SOVEREIGN_PROBE_SHARD")
    if sections_env:
        return "0" in sections_env.upper()
    if shard_env:
        try:
            k_s, n_s = shard_env.strip().split("/", 1)
            return "0" in SHARD_GROUPS[int(k_s) - 1]
        except (ValueError, IndexError):
            return False
    return True


def pacing_world_copy(db_path):
    """Copy the world file (and its WAL) BEFORE this process opens it, into
    the job's private scratch dir. The decade runs on this pristine copy, not
    on the live probe connection: the sections before it leave the shared
    world in a state world_restore does not undo (finances, people, rumours),
    so a decade run there would measure the pollution of whichever sections
    share its shard - 255 days mean in a shard, 331 standalone, same code.
    Returns the copy's path."""
    import shutil
    import tempfile
    work = os.environ.get("SOVEREIGN_PROBE_WORK_DIR") or tempfile.mkdtemp(
        prefix="war_pacing_")
    dst_dir = os.path.join(work, "pacing_world")
    shutil.rmtree(dst_dir, ignore_errors=True)
    os.makedirs(dst_dir)
    dst = os.path.join(dst_dir, "world.kuzu")
    shutil.copyfile(db_path, dst)
    if os.path.exists(db_path + ".wal"):
        shutil.copyfile(db_path + ".wal", dst + ".wal")
    # the forced-war cohort runs twice (current code, old fatigue literal),
    # each on its own pristine copy
    for tag in COHORT_VARIANTS:
        cdst = os.path.join(dst_dir, f"cohort_{tag}.kuzu")
        shutil.copyfile(db_path, cdst)
        if os.path.exists(db_path + ".wal"):
            shutil.copyfile(db_path + ".wal", cdst + ".wal")
    return dst


def people_refill(conn, d_prev, d_now):
    """The people's monthly step (manpower.month_step), as finance_sweep's
    _people_month calls it: this probe does not run the finance sweep, so
    without it casualties never refill and a realm that fights once stays
    crippled for the rest of the run. One call per month key crossed in
    (d_prev, d_now] (month_step is monotonic on the key)."""
    import datetime as _dt
    from db import manpower
    cur = _dt.date.fromordinal(d_prev)
    end = _dt.date.fromordinal(d_now)
    keys = []
    y, m = cur.year, cur.month
    while (y, m) <= (end.year, end.month):
        if (y, m) > (cur.year, cur.month):
            keys.append((y, m))
        m += 1
        if m > 12:
            y, m = y + 1, 1
    if not keys:
        return
    mst = manpower.load_state(conn)
    manpower.ensure_all(conn, mst)
    for (y, m) in keys:
        first = _dt.date(y, m, 1).toordinal()
        # F5: month_step grows no one unless handed a band (the economy's month_people
        # does that with each county's food band); this probe runs no economy, so "enough".
        manpower.month_step(conn, mst, min(first, d_now), f"{y:04d}-{m:02d}",
                            band_of=lambda cid: "enough")
    manpower.save_state(conn, mst)


def pacing_decade(conn, we, years=PACING_YEARS,
                  refill=PACING_REFILL):
    """March the real daily pass `years` game-years from the world's day and
    return the pacing figures. `conn` is a connection on a PRISTINE world
    (pacing_world_copy): nothing is restored, nothing is rolled back."""
    import statistics
    if os.environ.get("SOVEREIGN_PACING_NORAIDS") == "1":
        # a comparison run, never baselined: no border raid is ever valid, so the
        # real wars show how much the raids (and the 365-day truce each leaves)
        # crowd them out
        we.war_catalog.CBS["cb_border_raid"]["valid"] = lambda *a, **k: []
    d0 = _today(conn)
    we._configured["done"] = False
    _init_cursor(conn, we, d0)
    span = years * 365
    # 30-day strides, as section D marches: daily_pass replays every day of
    # the stride through _run_day (the `is_today` flag is unused there), so a
    # stride is the very same engine work as 30 one-day calls - section H
    # proves the equivalence - minus the per-call state load/save, ~2x faster.
    d = d0
    # Record each declaration's strength ratio (attacker / defender) for the
    # appetite distribution; observation only, the call passes straight through.
    ratios = []
    judged_log = []
    real_declare = we._declare_war

    def _spy_declare(conn_, ctx, cb_id, atk, dfn, *a, **k):
        exc = atk if atk in ctx.members(dfn) else None
        ratios.append(round(ctx.strength(atk) / max(1, ctx.strength(dfn, exclude=exc)), 3))
        # What the ENGINE judged at this declaration (observation only): the raid's
        # party ratio for a raid, the realm ratio as the battle will weigh it for
        # a war, and the declarer's own bar (war_appetite), so the floor check can
        # ask "below the floor ITS OWN path applies", not a fixed 0.55.
        try:
            raid = we.war_catalog.is_raid(cb_id)
            judged = (we._judged_raid_ratio(conn_, ctx, atk, dfn) if raid
                      else we._judged_ratio(conn_, ctx, atk, dfn))
            bar = we._appetite_of(conn_, ctx, ctx.ruler_of(atk))[0]
        except Exception as exc:        # observation must never change the run
            raid, judged, bar = False, -1.0, 0.0
            print(f"    (spy could not judge {cb_id}: {exc})", flush=True)
        judged_log.append({"cb": cb_id, "raid": bool(raid),
                           "raw": ratios[-1], "judged": round(float(judged), 3),
                           "bar": round(float(bar), 3)})
        return real_declare(conn_, ctx, cb_id, atk, dfn, *a, **k)
    we._declare_war = _spy_declare
    while d < d0 + span:
        d_prev = d
        d = min(d + PACING_STRIDE_DAYS, d0 + span)
        we.daily_pass(conn, d, [])
        if refill:
            people_refill(conn, d_prev, d)
        if d < d0 + span and hasattr(conn, "reopen"):
            conn.reopen()   # the world fold (db/world_fold.py): a fresh Database every stride
        if (d - d0) % 730 < PACING_STRIDE_DAYS:
            print(f"    ~{(d - d0) // 365} years in", flush=True)
    we._declare_war = real_declare
    wars = _rows(conn, "MATCH (w:WarNode) WHERE w.started_day >= $d0 "
                       "RETURN w.id, w.status, w.started_day, w.ended_day, "
                       "w.outcome, w.score, w.detail, w.cb ORDER BY w.id",
                 {"d0": d0})
    # RAIDS ARE COUNTED APART (2026-11-10, docs/OPEN_ITEMS "WAR PACING"): a raid
    # (war_catalog.is_raid, stamped detail.raid since world-titles R1, 10-28) is a
    # five-to-eight-week ride by a border party, not a war; the pacing baseline
    # (a 10-20 measure, before raids) describes REAL wars, so the real-war figures
    # below are the old ones' successors and the raids get figures and checks of
    # their own.
    raid_rows = [w for w in wars if we.war_catalog.is_raid(w[7])]
    wars = [w for w in wars if not we.war_catalog.is_raid(w[7])]
    raid_done = [w for w in raid_rows if w[1] == "ended" and int(w[3]) > 0]
    raid_days = sorted(int(w[3]) - int(w[2]) for w in raid_done)
    done = [w for w in wars if w[1] == "ended" and int(w[3]) > 0]
    days = [int(w[3]) - int(w[2]) for w in done]
    kinds = {}
    for w in done:
        k = _end_kind(w)
        kinds[k] = kinds.get(k, 0) + 1
    n = len(done)
    white = sum(v for k, v in kinds.items() if k.startswith("white"))
    cap = kinds.get("attacker_win", 0) + kinds.get("defender_win", 0)
    res = {
        "mean_days": round(sum(days) / n, 2) if n else 0.0,
        "median_days": float(statistics.median(days)) if n else 0.0,
        "wars_per_year": round(len(wars) / years, 3),
        "white_peace_share": round(white / n, 4) if n else 0.0,
        "capitulation_share": round(cap / n, 4) if n else 0.0,
        "sample_wars": n,
        "wars_started": len(wars),
        "still_open": len(wars) - n,
        "years": years,
        "end_kinds": dict(sorted(kinds.items())),
        "days": sorted(days),
        "declared_ratios": sorted(ratios),
        "judged_log": judged_log,
        "raids_started": len(raid_rows),
        "raids_per_year": round(len(raid_rows) / years, 3),
        "raid_days": raid_days,
        "raid_mean_days": round(sum(raid_days) / len(raid_days), 2)
        if raid_days else 0.0,
    }
    return res


class _FoldableConn:
    """A Connection whose Database can be closed and reopened under every holder
    (the world fold, db/world_fold.py; same shape as probe_finances._ReopenableConn).
    The decade runs thousands of days; a Database held open that long slows 6-10x."""

    def __init__(self, path):
        self.path = path
        self.db = kuzu.Database(path)
        self.real = kuzu.Connection(self.db)

    def execute(self, *a, **k):
        return self.real.execute(*a, **k)

    def __getattr__(self, name):
        return getattr(self.real, name)

    def shut(self):
        import gc
        self.real.__dict__.pop("_sov_stmt_cache", None)
        gc.collect()
        self.real.close()
        self.db.close()

    def reopen(self):
        self.shut()
        self.db = kuzu.Database(self.path)
        self.real = kuzu.Connection(self.db)


def section_pacing(we, pristine_db):
    print(f"0. simulated-decade pacing gate ({PACING_YEARS} years, daily pass)")
    import time
    t0 = time.time()
    pconn = _FoldableConn(pristine_db)
    # the same prelude main() gives the shared connection
    from db import drama_engine, death_engine, finance_engine
    drama_engine.ensure_schema(pconn)
    death_engine.ensure_schema(pconn)
    finance_engine.ensure_schema(pconn)
    finance_engine.ensure_money_scale(pconn)
    res = pacing_decade(pconn, we)
    try:
        pconn.shut()
    except Exception:
        pass
    print(f"    {res['wars_started']} wars declared "
          f"({res['wars_per_year']:.2f}/yr), {res['sample_wars']} began and "
          f"ended in the window, {res['still_open']} still open")
    print(f"    days declared->ended: mean {res['mean_days']:.1f}, "
          f"median {res['median_days']:.0f}, "
          f"min {min(res['days'], default=0)}, "
          f"max {max(res['days'], default=0)}")
    print(f"    end kinds: {res['end_kinds']}")
    print(f"    white-peace share {res['white_peace_share']:.3f}, "
          f"capitulation share {res['capitulation_share']:.3f}")
    print(f"    days list: {res['days']}")
    rs = res["declared_ratios"]
    print(f"    declaration ratios (atk/def strength): {rs}; "
          f"{sum(1 for r in rs if r < 0.8)} below 0.8, "
          f"{sum(1 for r in rs if r < 0.55)} below 0.55")
    print(f"    raids (counted apart): {res['raids_started']} "
          f"({res['raids_per_year']:.2f}/yr), mean {res['raid_mean_days']:.1f} d, "
          f"days {res['raid_days']}", flush=True)
    # The appetite floor, read where the engine applies it. The declarer's bar
    # (war_appetite) never falls below APPETITE_FLOOR_RATIO; a declaration is
    # judged on the ratio the engine itself used - the raid's party ratio
    # (_judged_raid_ratio) for a raid, the battle-weighed realm ratio
    # (_judged_ratio) for a war - and no path lets that fall below
    # AMBITION_FLOOR_FRAC of the bar (a direct declaration needs the bar itself,
    # an ambition is born from that fraction and declares when it is ready).
    # The banner ratio in `rs` is NOT what a raid is weighed on: a raid's four
    # 0.41s on 11-10 judged 1.31-1.33 against a bar of 0.768.
    jl = res["judged_log"]
    bad_bar = [x for x in jl if x["bar"] < we.APPETITE_FLOOR_RATIO - 1e-9]
    bad_judged = [x for x in jl if x["judged"] < we.AMBITION_FLOOR_FRAC * x["bar"]]
    print(f"    {len(jl)} declarations judged; "
          f"{sum(1 for x in jl if x['judged'] < x['bar'])} below their own bar "
          f"(ambition-born only), banner ratio below 0.55: "
          f"{sum(1 for r in rs if r < 0.55)}", flush=True)
    check("no declarer's bar below the appetite floor 0.55",
          not bad_bar, str(bad_bar))
    check("no declaration below the floor its own path applies "
          "(judged ratio >= AMBITION_FLOOR_FRAC x the declarer's bar)",
          bad_judged == [] and len(jl) == len(rs), str(bad_judged))
    check("the raids ran apart and kept their own pace "
          "(some raids, each inside the raid's days; a wipe-out may end one early)",
          res["raids_started"] > 0 and res["raid_days"]
          and min(res["raid_days"]) >= we.RAID_DAYS[0] // 2
          and max(res["raid_days"]) <= we.RAID_DAYS[1] + we.HERALD_DAYS_MAX + 7,
          f"{res['raids_started']} raids, days {res['raid_days']}")
    print(f"    ({time.time() - t0:.0f} s wall clock)", flush=True)
    check("the decade produced a sample of finished wars",
          res["sample_wars"] >= 3, f"{res['sample_wars']} wars")
    if os.environ.get("SOVEREIGN_PACING_WRITE_BASELINE") == "1":
        out = {k: res[k] for k in ("mean_days", "median_days",
                                   "wars_per_year", "white_peace_share",
                                   "capitulation_share", "sample_wars",
                                   "years")}
        out["end_kinds"] = res["end_kinds"]
        out["days"] = res["days"]
        out["wars_started"] = res["wars_started"]
        out["declared_ratios"] = res["declared_ratios"]
        out["measured_on"] = os.environ.get("SOVEREIGN_PACING_MEASURED_ON",
                                            "bb81b6d")
        coh = section_cohort(we, os.path.dirname(pristine_db))
        if coh:
            coh = {k: v for k, v in coh.items()
                   if k not in ("wall_s", "pairs_scanned", "last_day")}
            coh["measured_on"] = os.environ.get(
                "SOVEREIGN_COHORT_MEASURED_ON", out["measured_on"])
            out["cohort"] = coh
        with open(PACING_BASELINE_FILE, "w", encoding="utf-8") as fh:
            json.dump(out, fh, indent=2)
            fh.write("\n")
        print(f"    baseline WRITTEN to {PACING_BASELINE_FILE}")
        return
    try:
        with open(PACING_BASELINE_FILE, encoding="utf-8") as fh:
            base = json.load(fh)
    except Exception as exc:
        check("war_pacing_baseline.json is readable", False, str(exc))
        return
    check("the decade ran as many years as the baseline",
          int(base["years"]) == res["years"],
          f"{res['years']} vs {base['years']}")
    # The sample is SMALL (a handful of wars a decade), so the bands carry a
    # floor of one war's worth: wars_per_year may move by one war in the
    # decade, a share by one war in the sample. Below that the gate would trip
    # on a single die falling the other way. mean_days keeps the plain +-15 %.
    n = max(1, int(base["sample_wars"]))
    tol = {"mean_days": PACING_REL_BAND * float(base["mean_days"]),
           "wars_per_year": max(PACING_REL_BAND * float(base["wars_per_year"]),
                                1.0 / res["years"]),
           "white_peace_share": max(PACING_ABS_BAND, 1.0 / n),
           "capitulation_share": max(PACING_ABS_BAND, 1.0 / n)}
    for key in ("mean_days", "wars_per_year", "white_peace_share",
                "capitulation_share"):
        b, v = float(base[key]), float(res[key])
        check(f"{key} within +-{tol[key]:.3f} of baseline {b:.3f} "
              f"({b - tol[key]:.3f}..{b + tol[key]:.3f})",
              abs(v - b) <= tol[key] + 1e-9, f"{v:.3f}")
    if base.get("days") != res["days"]:
        print(f"    note: war durations moved (baseline {base.get('days')} "
              f"-> now {res['days']}); inside the band, but if a pacing "
              f"change was not intended, find out why")
    section_cohort(we, os.path.dirname(pristine_db))


def _cohort_pairs(conn, we):
    """Every ordered King/Duke pair, in a keyed deterministic order."""
    tops = list(we._evaluators(conn))
    pairs = [(a, b) for a in tops for b in tops if a != b]
    pairs.sort(key=lambda ab: (we.h01(f"cohort_pair|{ab[0]}|{ab[1]}"), ab))
    return pairs


def cohort_run(conn, we, n_target=COHORT_N):
    """Declare up to `n_target` wars through the engine's own _declare_war,
    one attempt a week, never above MAX_CONCURRENT_WARS, each between a pair
    the evaluator would accept (no shared realm, no truce, both hosts alive,
    no busy banner) on a cause whose own `valid` returns an opening. Natural
    AI declarations are switched off for the run (the cohort is the only
    source of wars). Marches the daily pass until every cohort war ends or
    COHORT_TAIL_DAYS after the last declaration. Returns the figures."""
    from db import war_catalog
    d0 = _today(conn)
    we._configured["done"] = False
    _init_cursor(conn, we, d0)
    pairs = _cohort_pairs(conn, we)
    cb_ids = sorted(war_catalog.all_ids())
    cohort = []
    fought, dead = {}, {}
    real_eval = we._evaluate_realm
    we._evaluate_realm = lambda *a, **k: None
    try:
        d, last_decl = d0, d0
        while True:
            d += COHORT_TICK_DAYS
            we.daily_pass(conn, d, [])
            if PACING_REFILL:
                people_refill(conn, d - COHORT_TICK_DAYS, d)
            wars = we.active_wars(conn)
            if len(cohort) < n_target and len(wars) < we.MAX_CONCURRENT_WARS:
                ctx = we.WarContext(conn, d)
                busy = we._tops_at_war(wars)
                tries = 0
                declared = False
                # least-used pairs first (static keyed order breaks ties); a
                # pair with no valid cause is retried a year later
                for a, b in sorted(pairs, key=lambda ab: (
                        fought.get(ab, 0), pairs.index(ab))):
                    if declared or tries >= COHORT_TRIES_PER_TICK:
                        break
                    if dead.get((a, b), -9999) > d - 365:
                        continue
                    if a in busy or b in busy or ctx.realm_top(a) in busy                             or ctx.realm_top(b) in busy:
                        continue
                    if ctx.realm_top(a) == ctx.realm_top(b):
                        continue
                    if ctx.truce_between(a, b):
                        continue
                    if ctx.strength(a) <= 0 or ctx.strength(b) <= 0:
                        continue
                    if not ctx.ruler_of(a) or not ctx.ruler_of(b):
                        continue
                    tries += 1
                    # a keyed rotation of the catalogue; first valid cause
                    rot = int(we.h01(f"cohort_cb|{a}|{b}|{d}") * len(cb_ids))
                    for cb_id in cb_ids[rot:] + cb_ids[:rot]:
                        ops = war_catalog.get(cb_id)["valid"](conn, ctx, a, b)
                        if ops:
                            wid = we._declare_war(conn, ctx, cb_id, a, b,
                                                  ops[0], d, [])
                            cohort.append(wid)
                            fought[(a, b)] = fought.get((a, b), 0) + 1
                            last_decl = d
                            declared = True
                            break
                    else:
                        dead[(a, b)] = d
            cset = set(cohort)
            open_n = sum(1 for w in we.active_wars(conn) if w["id"] in cset)
            exhausted = len(cohort) >= n_target
            if exhausted and open_n == 0:
                break
            if exhausted and d - last_decl > COHORT_TAIL_DAYS:
                break
            if open_n == 0 and d - last_decl > 730:
                break   # nothing fights and nothing new is valid
            if d - d0 > 40 * 365:
                break
    finally:
        we._evaluate_realm = real_eval
    rows = _rows(conn, "MATCH (w:WarNode) WHERE w.started_day >= $d0 "
                       "RETURN w.id, w.status, w.started_day, w.ended_day, "
                       "w.outcome, w.score, w.detail ORDER BY w.id",
                 {"d0": d0})
    cset = set(cohort)
    done = [w for w in rows if w[0] in cset and w[1] == "ended"
            and int(w[3]) > 0]
    fig = _cohort_figures(done, len(cohort))
    fig["pairs_scanned"] = f"{len(dead)} dead/{len(pairs)}"
    fig["last_day"] = d - d0
    return fig


def _cohort_figures(done, declared):
    days = sorted(int(w[3]) - int(w[2]) for w in done)
    kinds = {}
    for w in done:
        k = _end_kind(w)
        kinds[k] = kinds.get(k, 0) + 1
    n = len(done)
    white = sum(v for k, v in kinds.items() if k.startswith("white"))

    def share(x):
        return round(x / n, 4) if n else 0.0
    return {
        "declared": declared, "sample_wars": n,
        "mean_days": round(sum(days) / n, 2) if n else 0.0,
        "median_days": float(days[n // 2]) if n else 0.0,
        "white_peace_share": share(white),
        "attacker_win_share": share(kinds.get("attacker_win", 0)),
        "defender_win_share": share(kinds.get("defender_win", 0)),
        "end_kinds": dict(sorted(kinds.items())), "days": days,
    }


def section_cohort(we, pristine_dir):
    """The forced-war cohort: the natural decade yields a handful of finished
    wars, too few for the gate to see a change. Runs on its own world copies:
    once on the code as it stands, once with the old fatigue literal
    (FATIGUE_WHITE_MAX_SCORE = 20) so the effect of that change is visible.
    Returns the current-code figures for the baseline writer."""
    import time
    from db import drama_engine, death_engine, finance_engine
    print(f"0b. forced-war cohort (N={COHORT_N}, weekly declarations, "
          f"<= {we.MAX_CONCURRENT_WARS} at once)")
    results = {}
    for tag in COHORT_VARIANTS:
        t0 = time.time()
        path = os.path.join(pristine_dir, f"cohort_{tag}.kuzu")
        cdb = kuzu.Database(path)
        c = kuzu.Connection(cdb)
        drama_engine.ensure_schema(c)
        death_engine.ensure_schema(c)
        finance_engine.ensure_schema(c)
        finance_engine.ensure_money_scale(c)
        old_lit = we.FATIGUE_WHITE_MAX_SCORE
        if tag == "old":
            we.FATIGUE_WHITE_MAX_SCORE = 20
        try:
            results[tag] = cohort_run(c, we)
        finally:
            we.FATIGUE_WHITE_MAX_SCORE = old_lit
        try:
            c.close()
            cdb.close()
        except Exception:
            pass
        results[tag]["wall_s"] = round(time.time() - t0)
    for tag in COHORT_VARIANTS:
        r = results[tag]
        label = "current code" if tag == "new" else "old fatigue literal (20)"
        print(f"    [{label}] declared {r['declared']}, finished "
              f"{r['sample_wars']}, mean {r['mean_days']:.1f} d, median "
              f"{r['median_days']:.0f}, white {r['white_peace_share']:.3f}, "
              f"attacker {r['attacker_win_share']:.3f}, defender "
              f"{r['defender_win_share']:.3f}, kinds {r['end_kinds']}, "
              f"pairs {r['pairs_scanned']}, {r['last_day']} d, "
              f"{r['wall_s']} s")
        print(f"      days: {r['days']}", flush=True)
    res = results["new"]
    check("the cohort finished a sample of wars",
          res["sample_wars"] >= max(5, COHORT_N // 2),
          f"{res['sample_wars']} of {res['declared']}")
    if os.environ.get("SOVEREIGN_PACING_WRITE_BASELINE") == "1":
        return res
    try:
        with open(PACING_BASELINE_FILE, encoding="utf-8") as fh:
            base = json.load(fh).get("cohort")
    except Exception as exc:
        check("war_pacing_baseline.json is readable (cohort)", False, str(exc))
        return None
    if not base:
        check("war_pacing_baseline.json carries a cohort block", False,
              "re-baseline with SOVEREIGN_PACING_WRITE_BASELINE=1")
        return None
    n = max(1, int(base["sample_wars"]))
    shr = max(COHORT_SHARE_FLOOR, 1.0 / (n ** 0.5))
    b, v = float(base["mean_days"]), float(res["mean_days"])
    tol = PACING_REL_BAND * b
    check(f"cohort mean_days within +-{tol:.1f} of baseline {b:.1f}",
          abs(v - b) <= tol + 1e-9, f"{v:.1f}")
    for key in ("white_peace_share", "attacker_win_share",
                "defender_win_share"):
        b, v = float(base[key]), float(res[key])
        check(f"cohort {key} within +-{shr:.3f} of baseline {b:.3f}",
              abs(v - b) <= shr + 1e-9, f"{v:.3f}")
    return None


def _craft_war(conn, we, cb_id, atk, dfd, goal, claimant, day, score=0,
               status="raging"):
    ctx = we.WarContext(conn, day)
    wid = we._declare_war(conn, ctx, cb_id, atk, dfd,
                          {"goal_title": goal, "claimant_cid": claimant},
                          day, [])
    conn.execute("MATCH (w:WarNode {id: $id}) SET w.status = $st, "
                 "w.score = $s", {"id": wid, "st": status, "s": score})
    rows = we.active_wars(conn) if status != "ended" else []
    for w in rows:
        if w["id"] == wid:
            return w
    keys = ("id", "cb", "attacker_title", "defender_title", "goal_title",
            "claimant_cid", "started_day", "status", "score", "holy", "detail")
    r = _one(conn, "MATCH (w:WarNode {id: $id}) RETURN w.id, w.cb, "
                   "w.attacker_title, w.defender_title, w.goal_title, "
                   "w.claimant_cid, w.started_day, w.status, w.score, "
                   "w.holy, w.detail", {"id": wid})
    return dict(zip(keys, r))


def section_e(conn, we, wc, snap):
    print("E. peace-term edge scripts")
    d0 = _today(conn)
    ctx = we.WarContext(conn, d0)
    evs = we._evaluators(conn)
    pairs = _live_pairs(we, conn, ctx)
    if not pairs:
        check("peace fixtures (skipped: no cross-realm pair)", True)
        return
    a, b = sorted(pairs)[0]

    # -- gold_pct with tier cap (border raid, attacker wins)
    world_restore(conn, snap)
    # the TITLE's own coin, not ctx.gold(): that gauge is the ruler's pooled
    # chest (every title he holds), but the tribute is cut from the one title
    gold_a0 = _one(conn, "MATCH (t:TitleNode {id: $t}) RETURN coalesce(t.gold, 0)", {"t": a})[0]
    gold_b0 = _one(conn, "MATCH (t:TitleNode {id: $t}) RETURN coalesce(t.gold, 0)", {"t": b})[0]
    war = _craft_war(conn, we, "cb_border_raid", a, b, b, "", d0, score=60)
    we._make_peace(conn, war, "attacker", d0 + 100, [])
    ga = _one(conn, "MATCH (t:TitleNode {id: $t}) RETURN t.gold", {"t": a})[0]
    gb = _one(conn, "MATCH (t:TitleNode {id: $t}) RETURN t.gold", {"t": b})[0]
    moved = ga - gold_a0
    tier_b = _one(conn, "MATCH (t:TitleNode {id: $t}) RETURN t.tier",
                  {"t": b})[0]
    from db import death_engine as de_mod
    from db import war_catalog as wc_mod
    # cap_x comes from the catalog term itself (knob-proof — the finances
    # epic re-anchored it to pence).
    cap_x = next(op["cap_x"] for op
                 in wc_mod.CBS["cb_border_raid"]["terms"]["attacker"]
                 if op.get("op") == "gold_pct")
    cap = cap_x * de_mod.TIER_ORDER.get(tier_b, 1)
    check("raid tribute moved gold loser -> winner",
          moved > 0 and gb == gold_b0 - moved, f"moved {moved} a={a} b={b} gb={gb} gb0={gold_b0}")
    check("tribute respects the tier cap", moved <= cap,
          f"{moved} > cap {cap}")
    check("war closed with outcome + truce",
          _one(conn, "MATCH (w:WarNode {id: $id}) RETURN w.status, w.outcome",
               {"id": war["id"]})[0] == "ended"
          and bool(_one(conn, "MATCH (:TitleNode)-[tr:TRUCE_WITH]->"
                              "(:TitleNode) WHERE tr.war_id = $w RETURN tr",
                        {"w": war["id"]})))
    re_peace = _one(conn, "MATCH (w:WarNode {id: $id}) RETURN w.detail",
                    {"id": war["id"]})
    we._make_peace(conn, dict(war, status="ended"), "attacker", d0 + 101, [])
    re_peace2 = _one(conn, "MATCH (w:WarNode {id: $id}) RETURN w.detail",
                     {"id": war["id"]})
    check("re-running peace is a no-op", re_peace == re_peace2)

    # -- transfer_de_facto (de jure war) — search all evaluators like B does
    world_restore(conn, snap)
    ctx = we.WarContext(conn, d0)
    dj_done = False
    for cand in evs:
        if cand.startswith("probe_"):
            continue
        dj = ctx.de_jure_subtree(cand)
        goal = next((t for t in dj if t != cand), None)
        opp = next((e for e in evs if e != cand
                    and ctx.realm_top(e) != ctx.realm_top(cand)), None)
        if not goal or not opp:
            continue
        war = _craft_war(conn, we, "cb_de_jure", cand, opp, goal, "", d0, 60)
        we._make_peace(conn, war, "attacker", d0 + 100, [])
        liege = _one(conn, "MATCH (t:TitleNode {id: $t})-"
                           "[:DE_FACTO_VASSAL_OF]->(l:TitleNode) "
                           "RETURN l.id", {"t": goal})
        # world-titles A10 (2): a Count goal whose de-jure DUKE already sits
        # inside the winner's de facto realm is wired under THAT duke, not
        # straight under the winner - so the expected liege is the winner or
        # that duke (when its de facto chain climbs to the winner).
        _ok = {cand}
        _dj = _one(conn, "MATCH (t:TitleNode {id: $g})-[:DE_JURE_VASSAL_OF]->"
                         "(d:TitleNode) WHERE t.tier = 'Count' AND "
                         "d.tier = 'Duke' RETURN d.id", {"g": goal})
        if _dj and _dj[0] != cand:
            _cur, _seen = _dj[0], set()
            while _cur and _cur != cand and _cur not in _seen:
                _seen.add(_cur)
                _up = _one(conn, "MATCH (a:TitleNode {id: $a})-"
                                 "[:DE_FACTO_VASSAL_OF]->(b:TitleNode) "
                                 "RETURN b.id", {"a": _cur})
                _cur = _up[0] if _up else None
            if _cur == cand:
                _ok.add(_dj[0])
        check("de-jure victory rewires de-facto fealty",
              bool(liege) and liege[0] in _ok, f"{liege} ok={_ok} goal={goal}")
        dj_done = True
        break
    if not dj_done:
        check("transfer_de_facto (skipped: no de jure vassal)", True)

    # -- transfer_title (succession war)
    world_restore(conn, snap)
    ctx = we.WarContext(conn, d0)
    claimant = ctx.ruler_of(a)
    goal_row = sorted(ctx.counties(b))
    if claimant and goal_row:
        goal = goal_row[0][0]
        conn.execute("MATCH (c:Character {id: $c}), (t:TitleNode {id: $t}) "
                     "CREATE (c)-[:CLAIM_ON {kind: 'succession', "
                     "since_day: $d, expires_day: $e}]->(t)",
                     {"c": claimant, "t": goal, "d": d0, "e": d0 + 3650})
        war = _craft_war(conn, we, "cb_succession", a, b, goal, claimant,
                         d0, 60)
        we._make_peace(conn, war, "attacker", d0 + 100, [])
        holder = _one(conn, "MATCH (c:Character)-[:HOLDS_TITLE]->"
                            "(t:TitleNode {id: $t}) RETURN c.id", {"t": goal})
        claim_left = _one(conn, "MATCH (c:Character {id: $c})-[r:CLAIM_ON]->"
                                "(t:TitleNode {id: $t}) RETURN r",
                          {"c": claimant, "t": goal})
        check("succession victory seats the claimant",
              holder and holder[0] == claimant, str(holder))
        check("the winning claim is consumed", not claim_left)
    else:
        check("transfer_title (skipped: no claimant/goal)", True)

    # -- depose_to_heir (excommunication war)
    world_restore(conn, snap)
    ctx = we.WarContext(conn, d0)
    deposed_checked = False
    for cand in evs:
        if cand.startswith("probe_"):
            continue
        if ctx.realm_top(cand) == ctx.realm_top(a) and cand != b:
            continue
        row = _one(conn, "MATCH (c:Character)-[:HOLDS_TITLE]->"
                         "(t:TitleNode {id: $t}) WHERE "
                         "coalesce(c.is_dead, false) = false "
                         "RETURN c.id, t.succession_law", {"t": cand})
        if not row:
            continue
        holder, law = row
        line = de_mod.line_of_succession(conn, holder, law)
        succ = next((c for c in line if c != holder), None)
        if not succ:
            continue
        atk2 = next((e for e in evs if e != cand
                     and ctx.realm_top(e) != ctx.realm_top(cand)), None)
        if not atk2:
            continue
        war = _craft_war(conn, we, "cb_excommunicated", atk2, cand, cand,
                         "", d0, 60)
        we._make_peace(conn, war, "attacker", d0 + 100, [])
        new_holder = _one(conn, "MATCH (c:Character)-[:HOLDS_TITLE]->"
                                "(t:TitleNode {id: $t}) RETURN c.id",
                          {"t": cand})
        check("the cast-out ruler steps down for his heir",
              new_holder and new_holder[0] == succ,
              f"{new_holder} vs {succ}")
        deposed_checked = True
        break
    if not deposed_checked:
        check("depose_to_heir (skipped: no ruler with an heir)", True)

    # -- convert_state_religion + fervor settlement + the reserved slot
    # (search all live pairs for a differing-faith match — the fixed pair
    # above may share a church)
    world_restore(conn, snap)
    ctx = we.WarContext(conn, d0)
    hpair = next(((x, y) for x, y in _live_pairs(we, conn, ctx)
                  if ctx.faith_of(x) and ctx.faith_of(y)
                  and ctx.faith_of(x) != ctx.faith_of(y)), None)
    if hpair:
        a2, b2 = hpair
        fa, fb = ctx.faith_of(a2), ctx.faith_of(b2)
    else:
        fa = fb = None
    if fa and fb and fa != fb:
        conn.execute("MATCH (r:ReligionNode {id: $r}) SET r.fervor = 90",
                     {"r": fa})
        war = _craft_war(conn, we, "cb_holy_war", a2, b2, b2, "", d0, 60)
        slot = json.loads(_one(
            conn, "MATCH (g:GameState) RETURN coalesce(g.religion_state, "
                  "'{}')")[0] or "{}").get("holy_war")
        check("declaring holy war fills the reserved slot",
              bool(slot) and slot.get("war_id") == war["id"], str(slot))
        we._make_peace(conn, war, "attacker", d0 + 100, [])
        new_faith = _one(conn, "MATCH (t:TitleNode {id: $t})-"
                               "[:STATE_RELIGION]->(r:ReligionNode) "
                               "RETURN r.id", {"t": b2})
        check("holy victory converts the loser's state faith",
              new_faith and new_faith[0] == fa, str(new_faith))
        ferv_a = _one(conn, "MATCH (r:ReligionNode {id: $r}) "
                            "RETURN r.fervor", {"r": fa})[0]
        check("victory spends the winner's fervor (90 -> 65)",
              int(ferv_a) == 90 + we.FERVOR_HOLY_WIN, str(ferv_a))
        slot2 = json.loads(_one(
            conn, "MATCH (g:GameState) RETURN coalesce(g.religion_state, "
                  "'{}')")[0] or "{}").get("holy_war")
        check("peace clears the reserved slot", not slot2, str(slot2))
    else:
        check("holy conversion (skipped: no differing-faith pair)", True)
    world_restore(conn, snap)


def section_f(conn, we, snap):
    print("F. instrument legality — war begins on delivery")
    d0 = _today(conn)
    world_restore(conn, snap)
    we._configured["done"] = False
    _init_cursor(conn, we, d0)
    ctx = we.WarContext(conn, d0)
    evs = we._evaluators(conn)
    pairs = _live_pairs(we, conn, ctx)
    if not pairs:
        check("instrument fixture (skipped)", True)
        return
    a, b = sorted(pairs)[0]
    war = _craft_war(conn, we, "cb_border_raid", a, b, b, "", d0 + 1,
                     status="herald")
    det = json.loads(war["detail"])
    delivery = int(det["delivery_day"])
    check("the herald takes 1-3 days on the road",
          d0 + 2 <= delivery <= d0 + 4, str(delivery))
    for d in range(d0 + 1, delivery):
        we.daily_pass(conn, d, [])
        st = _one(conn, "MATCH (w:WarNode {id: $id}) RETURN w.status, w.score",
                  {"id": war["id"]})
        if st[0] != "herald" or st[1] != 0:
            check("no war before the letter lands", False, str(st))
            world_restore(conn, snap)
            return
    check("no war before the letter lands", True)
    we.daily_pass(conn, delivery, [])
    st = _one(conn, "MATCH (w:WarNode {id: $id}) RETURN w.status",
              {"id": war["id"]})
    check("delivery makes it legal", st and st[0] == "raging", str(st))
    ev = _one(conn, "MATCH (e:EventNode) WHERE e.type = 'war_event' AND "
                    "e.template_key = 'war_declared' AND e.subject_id = $w "
                    "RETURN e.id, e.detail", {"w": war["id"]})
    check("the declaration made news", bool(ev))
    world_restore(conn, snap)


def section_g(conn, we, snap):
    print("G. news latency")
    d0 = _today(conn)
    world_restore(conn, snap)
    we._configured["done"] = False
    _init_cursor(conn, we, d0)
    ctx = we.WarContext(conn, d0)
    evs = we._evaluators(conn)
    pairs = _live_pairs(we, conn, ctx)
    if not pairs:
        check("news fixture (skipped)", True)
        return
    a, b = sorted(pairs)[0]
    war = _craft_war(conn, we, "cb_border_raid", a, b, b, "", d0 + 1,
                     status="herald")
    det = json.loads(war["detail"])
    delivery = int(det["delivery_day"])
    for d in range(d0 + 1, delivery + 1):
        we.daily_pass(conn, d, [])
    # Other AI declarations can land inside the fixture window (they are
    # deterministic, not noise) — every assertion pins to OUR war's event.
    ev = _one(conn, "MATCH (e:EventNode) WHERE e.type = 'war_event' AND "
                    "e.subject_id = $w RETURN e.id, e.detail",
              {"w": war["id"]})
    det_ev = json.loads(ev[1])
    news_at = det_ev["news_at"]
    target_text = det_ev["text"]
    check("war news matures three days out",
          news_at == delivery * 1440 + 600 + 3 * 1440, str(news_at))
    # WORD, NOT A BANNER (2026-09-23): matured war news is handed to the
    # word door (db/word.py) — the steward brings the talk of the realm by
    # mouth — and the pass itself returns no lines, ever.
    def _worded():
        row = _one(conn, "MATCH (e:EventNode {id: $id}) RETURN e.detail",
                   {"id": ev[0]})
        return (json.loads(row[0] or "{}").get("word") or {}) if row else {}
    early = we.news_for_player(conn, now_min=news_at - 10)
    check("no word before its time", early == [] and not _worded(),
          str(_worded()))
    lines = we.news_for_player(conn, now_min=news_at + 10)
    w1 = _worded()
    check("matured news is handed to the door once (no banner)",
          lines == [] and w1.get("kind") == "war"
          and w1.get("scope") == "household"
          and target_text in (w1.get("facts") or []), str(w1))
    again = we.news_for_player(conn, now_min=news_at + 20)
    check("and only once", again == [] and _worded() == w1, str(again))
    world_restore(conn, snap)


def section_h(conn, we, snap):
    print("H. catch-up equivalence (120 daily vs one jump)")
    d0 = _today(conn)
    span = 120
    world_restore(conn, snap)
    we._configured["done"] = False
    _init_cursor(conn, we, d0)
    base = world_snapshot(conn)   # includes the initialized cursor blob

    for d in range(d0 + 1, d0 + span + 1):
        we.daily_pass(conn, d, [])
    fp_daily = war_fingerprint(conn)

    world_restore(conn, base)
    we._configured["done"] = False
    we.daily_pass(conn, d0 + span, [])
    fp_jump = war_fingerprint(conn)

    _why = _fp_diff(fp_daily, fp_jump)
    if fp_daily != fp_jump and isinstance(fp_daily.get("wars"), list):
        # the war rows' detail is a long JSON: name the keys that differ
        for ra, rb in zip(fp_daily["wars"], fp_jump["wars"]):
            if ra != rb:
                try:
                    da, db_ = json.loads(ra[-1]), json.loads(rb[-1])
                    _why += (f"\n  war {ra[0]} head {ra[:6]} vs {rb[:6]}; detail keys differ: "
                             + str({k: (str(da.get(k))[:150], str(db_.get(k))[:150])
                                    for k in set(da) | set(db_)
                                    if da.get(k) != db_.get(k)}))
                except Exception as exc:
                    _why += f"\n  (detail diff failed: {exc})"
                break
    check("N daily passes == one N-day jump", fp_daily == fp_jump, _why)
    world_restore(conn, snap)


def section_i(conn, we, snap):
    print("I. succession claims")
    world_restore(conn, snap)
    d0 = _today(conn)
    from db import death_engine as de_mod
    rows = _rows(conn, "MATCH (c:Character)-[:HOLDS_TITLE]->(t:TitleNode) "
                       "WHERE coalesce(c.is_dead, false) = false "
                       "RETURN c.id, t.id, t.succession_law")
    fixture = None
    for cid, tid, law in sorted(rows):
        line = de_mod.line_of_succession(conn, cid, law)
        if len(line) >= 2:
            fixture = (cid, tid, law, line)
            break
    if not fixture:
        check("claims fixture (skipped: no ruler with two heirs)", True)
        return
    cid, tid, law, line = fixture
    results = [{"title_id": tid, "via": "blood", "successor_id": line[0]}]
    we.on_succession(conn, cid, results, d0 * 1440)
    claims = _rows(conn, "MATCH (c:Character)-[cl:CLAIM_ON]->"
                         "(t:TitleNode {id: $t}) RETURN c.id, cl.kind",
                   {"t": tid})
    passed_over = set(line[1:3])
    got = {c[0] for c in claims}
    check("passed-over heirs nurse claims", got == passed_over,
          f"{got} vs {passed_over}")
    we.on_succession(conn, cid, results, d0 * 1440)
    claims2 = _rows(conn, "MATCH (c:Character)-[cl:CLAIM_ON]->"
                          "(t:TitleNode {id: $t}) RETURN c.id", {"t": tid})
    check("claims are minted once", len(claims2) == len(claims))
    escheat = [{"title_id": tid, "via": "escheat", "successor_id": ""}]
    world_restore(conn, snap)
    we.on_succession(conn, cid, escheat, d0 * 1440)
    claims3 = _rows(conn, "MATCH (c:Character)-[:CLAIM_ON]->"
                          "(t:TitleNode {id: $t}) RETURN c.id", {"t": tid})
    check("escheats breed no pretenders", not claims3)
    world_restore(conn, snap)


def _all_strengths(conn):
    return {r[0]: int(r[1]) for r in _rows(
        conn, "MATCH (t:TitleNode) RETURN t.id, "
              "coalesce(t.military_strength, 0)")}


def _gold_of(conn, tid):
    row = _one(conn, "MATCH (t:TitleNode {id: $t}) "
                     "RETURN coalesce(t.gold, 0)", {"t": tid})
    return int(row[0]) if row else 0


def section_j(conn, we, snap):
    """M2a: muster conservation — banners leave the fields exactly once."""
    print("J. muster conservation")
    d0 = _today(conn)
    world_restore(conn, snap)
    we._configured["done"] = False
    _init_cursor(conn, we, d0)
    ctx = we.WarContext(conn, d0)
    evs = we._evaluators(conn)
    pairs = _live_pairs(we, conn, ctx)
    if not pairs:
        check("muster fixture (skipped: no cross-realm pair)", True)
        return None
    a, b = sorted(pairs)[0]
    pre = _all_strengths(conn)
    war = _craft_war(conn, we, "cb_border_raid", a, b, b, "", d0 + 1)
    end = d0 + 1 + we.MUSTER_DAYS_ATK
    for d in range(d0 + 1, end + 1):
        we.daily_pass(conn, d, [])
    hosts = we._hosts_of(conn, war["id"])
    check("both hosts mustered on time",
          "attacker" in hosts and "defender" in hosts, str(sorted(hosts)))
    if len(hosts) < 2:
        return None
    now = _all_strengths(conn)
    ok, detail = True, ""
    for side, host in sorted(hosts.items()):
        con = json.loads(host["contributions"] or "{}")
        top = host["owner_title"]
        if con.get(top) != pre[top]:
            ok, detail = False, f"{side} top gave {con.get(top)} of {pre[top]}"
        for t, c in sorted(con.items()):
            if pre[t] - now[t] != c:
                ok, detail = False, f"{t}: pre {pre[t]} now {now[t]} gave {c}"
        if int(host["banners"]) > sum(con.values()) or int(host["banners"]) <= 0:
            ok, detail = False, f"{side} banners {host['banners']} vs " \
                                f"commits {sum(con.values())}"
    check("deductions == contributions; the top empties his fields", ok, detail)
    neg = _rows(conn, "MATCH (t:TitleNode) WHERE t.military_strength < 0 "
                      "RETURN t.id")
    check("no strength below zero", not neg, str(neg[:3]))
    ev = _one(conn, "MATCH (e:EventNode) WHERE e.type = 'war_event' AND "
                    "e.template_key STARTS WITH 'war_muster' AND "
                    "e.subject_id = $w RETURN e.id", {"w": war["id"]})
    check("the muster made news", bool(ev))

    # M2b: the token levy — real souls flagged away, gone from the rosters
    away = we.away_cids(conn)
    if away:
        total = sum(len(json.loads(h["levy"] or "[]")) for h in hosts.values())
        check("levy respects the per-host cap",
              all(len(json.loads(h["levy"] or "[]")) <= we.LEVY_HOST_CAP
                  for h in hosts.values()), str(total))
        cid = sorted(away)[0]
        fort = _one(conn, "MATCH (c:Character {id: $c})-[:LOCATED_IN]->"
                          "(b:LocationNode)<-[:CONTAINS]-(f:LocationNode) "
                          "WHERE f.type = 'Fortification' RETURN f.id",
                    {"c": cid})
        if not fort:
            # lazy pre-materialization households live on the fort itself
            fort = _one(conn, "MATCH (c:Character {id: $c})-[:LOCATED_IN]->"
                              "(f:LocationNode) WHERE f.type = "
                              "'Fortification' RETURN f.id", {"c": cid})
        if fort:
            from db import drama_engine as dr
            roster = dr._load_roster(conn, fort[0])
            check("levy souls are absent from the castle roster",
                  all(m["cid"] not in away for m in roster))
        else:
            check("levy roster gap (skipped: levy soul not under a fort)",
                  True)
    else:
        check("token levy (skipped: no staffed households in belligerent "
              "realms)", True)
    return {"war": war, "pre": pre, "cursor": end, "tops": (a, b)}


def section_k(conn, we, snap, jstate):
    """M2a: the coin cycle — upkeep drains, peace demobilizes, fields refill."""
    print("K. coin: upkeep, demobilize, replenish")
    if not jstate:
        check("coin fixture (skipped: no muster)", True)
        world_restore(conn, snap)
        return
    war, cursor = jstate["war"], jstate["cursor"]
    a, b = jstate["tops"]
    gold_pre = {a: _gold_of(conn, a), b: _gold_of(conn, b)}
    for d in range(cursor + 1, cursor + 29):
        we.daily_pass(conn, d, [])
    cursor += 28
    st = _one(conn, "MATCH (w:WarNode {id: $id}) RETURN w.status",
              {"id": war["id"]})
    if st and st[0] == "raging":
        check("four weeks of war cost the attacker coin",
              _gold_of(conn, a) < gold_pre[a],
              f"{gold_pre[a]} -> {_gold_of(conn, a)}")
        check("and the defender too",
              _gold_of(conn, b) < gold_pre[b],
              f"{gold_pre[b]} -> {_gold_of(conn, b)}")
    else:
        check("war ended early — upkeep assert skipped (indemnity moved gold)",
              True)
    # force the peace and watch the survivors ride home
    keys = ("id", "cb", "attacker_title", "defender_title", "goal_title",
            "claimant_cid", "started_day", "status", "score", "holy", "detail")
    r = _one(conn, "MATCH (w:WarNode {id: $id}) RETURN w.id, w.cb, "
                   "w.attacker_title, w.defender_title, w.goal_title, "
                   "w.claimant_cid, w.started_day, w.status, w.score, "
                   "w.holy, w.detail", {"id": war["id"]})
    wdict = dict(zip(keys, r))
    hosts_before = we._hosts_of(conn, war["id"])
    strengths_mid = _all_strengths(conn)
    if wdict["status"] != "ended":
        we._make_peace(conn, wdict, "attacker", cursor, [])
    hosts_after = we._hosts_of(conn, war["id"])
    check("peace disbands the hosts",
          all(h["state"] == "disbanded" for h in hosts_after.values()),
          str({s: h["state"] for s, h in hosts_after.items()}))
    # THIS war's levy and knights: on a big world the 28 days above also let
    # the ruler AI declare other wars whose hosts are rightly still out, so the
    # world-wide away set is not the thing to test.
    ours = set()
    for _h in hosts_before.values():
        for _blob in (_h.get("levy"), _h.get("knights")):
            try:
                ours |= set(json.loads(_blob or "[]"))
            except Exception:
                pass
    still_out = ours & we.away_cids(conn)
    check("the levy comes home at peace", not still_out,
          f"{len(still_out)} of this war's {len(ours)} named souls still away")
    now = _all_strengths(conn)
    ok_home = True
    for side, host in sorted(hosts_before.items()):
        if host["state"] == "disbanded":
            continue
        con = json.loads(host["contributions"] or "{}")
        top = host["owner_title"]
        if con.get(top, 0) > 0 and int(host["banners"]) > 0 \
                and now[top] <= strengths_mid[top]:
            ok_home = False
    check("survivors ride home to their senders", ok_home)
    caps = json.loads(_one(conn, "MATCH (g:GameState) RETURN "
                                 "coalesce(g.war_state, '{}')")[0]
                      or "{}").get("mil_cap") or {}
    # Military options: a county's cap is its people's room in arms and
    # moves with them, so the honest invariant is that no county ever
    # fields more men than it has; realm titles keep a fixed household cap.
    try:
        from db import manpower as _mp
        _mst = _mp.load_state(conn)
        _p_top, _p_kb_cap, _ = _mp._player_top_knight_banners(
            conn, include_riding=True)
        _people_total = {}
        for _cid, _pp in (_mst.get("counties") or {}).items():
            _tid = _mp.title_of_county(conn, _cid)
            if _tid:
                _kn_b = _p_kb_cap if _tid == _p_top else 0
                _people_total[_tid] = int(_pp.get("total") or 0) + _kn_b
    except Exception:
        _people_total = {}
    over = [t for t, s in now.items()
            if (t in _people_total and s > _people_total[t])
            or (t not in _people_total and caps.get(t) and s > int(caps[t]))]
    check("no title above its cap (people for counties, household above)",
          not over, str(over[:3]))
    # Military options: the fields are the PEOPLE. After a sync a county's
    # strength is its men in arms less the banners away with a host, and a
    # realm title's is its household less the same. Growth belongs to the
    # people now (monthly, slow); the old "1% of the deficit a week" is gone,
    # so the check is the equality, read after a fresh sync.
    for d in range(cursor + 1, cursor + 22):
        we.daily_pass(conn, d, [])
    we.refresh_caps(conn)
    now2 = _all_strengths(conn)
    try:
        from db import manpower as _mp
        _mst = _mp.load_state(conn)
        _away = _mp.away_banners(conn)
        _men = we._company_men_by_title(conn) or {}
        _p_top, _p_kb, _ = _mp._player_top_knight_banners(conn)
        bad = []
        for _cid, _pp in sorted((_mst.get("counties") or {}).items()):
            _tid = _mp.title_of_county(conn, _cid)
            if not _tid or _tid not in now2:
                continue
            _kn_b = _p_kb if _tid == _p_top else 0
            want = max(0, _mp.levy_pool(_pp, _men.get(_tid, 0)) + _kn_b
                       - int(_away.get(_tid, 0)))
            if int(now2[_tid]) != want:
                bad.append((_tid, int(now2[_tid]), want))
        check("after a sync every county stands at its men in arms less "
              "banners away", not bad, str(bad[:3]))
    except Exception as exc:
        check("the people's sync is readable", False, str(exc))
    over2 = [t for t, s in now2.items()
             if (t in _people_total and s > _people_total[t])
             or (t not in _people_total and caps.get(t) and s > int(caps[t]))]
    check("the sync never overshoots the cap", not over2, str(over2[:3]))
    _knights_p3_checks(conn, we, snap)
    world_restore(conn, snap)


def _knights_p3_checks(conn, we, snap):
    """Knights epic Phase P3 — knights in war and on the road (manpower,
    muster_ids, martial bands + diminishing edge, battle citation hook,
    road knights, and active train escort clamp)."""
    print("K2. knights in war & on the road (P3)")
    world_restore(conn, snap)
    from db import (knights as _kn, manpower as _mp, finance_engine as _fe,
                    finance_military as _fm, lieges as _lg,
                    journey_runtime as _jr, merchant_travel as _mt)
    import war_api as _wa
    import travel_api as _ta

    prow = _one(conn, "MATCH (p:Character) WHERE 'Player' IN p.roles "
                      "RETURN p.id ORDER BY p.id LIMIT 1")
    if not prow:
        check("knights P3 fixture (skipped: no player)", True)
        return
    pid = prow[0]
    p_top = _lg.top_title(conn, pid)
    if not p_top:
        check("knights P3 fixture (skipped: no player title)", True)
        return

    # 1. Martial band & diminishing returns math (>6 knights)
    check("martial bands map hopeless/green/seasoned/veteran/master",
          we.knight_martial_band(0) == "hopeless"
          and we.knight_martial_band(4) == "hopeless"
          and we.knight_martial_band(5) == "green"
          and we.knight_martial_band(8) == "green"
          and we.knight_martial_band(9) == "seasoned"
          and we.knight_martial_band(12) == "seasoned"
          and we.knight_martial_band(13) == "veteran"
          and we.knight_martial_band(16) == "veteran"
          and we.knight_martial_band(17) == "master"
          and we.knight_martial_band(20) == "master"
          and we.KNIGHT_BAND_PTS == {
              "hopeless": 0.10,
              "green": 0.15,
              "seasoned": 0.25,
              "veteran": 0.35,
              "master": 0.45,
          })
    cands = [r[0] for r in _rows(
        conn, "MATCH (c:Character) WHERE NOT 'Player' IN c.roles "
              "AND coalesce(c.is_dead, false) = false "
              "RETURN c.id ORDER BY c.id LIMIT 8")]
    if len(cands) >= 8:
        saved_m = {
            c: _one(
                conn,
                "MATCH (x:Character {id: $c}) RETURN x.martial, coalesce(x.lance_men, -1)",
                {"c": c},
            )
            for c in cands
        }
        try:
            # Verify all 5 slugs in knight_edge_of scaled by lance_strength / LANCE_REF
            # (master > veteran > seasoned > green > hopeless)
            for c, mv in zip(cands[:5], [2, 6, 10, 15, 18]):
                conn.execute("MATCH (x:Character {id: $c}) SET x.martial = $m",
                             {"c": c, "m": mv})
                _kn.set_lance_men(conn, c, 3, why="probe_slug")
            e_hopeless = we.knight_edge_of(conn, [cands[0]])
            e_green = we.knight_edge_of(conn, [cands[1]])
            e_seasoned = we.knight_edge_of(conn, [cands[2]])
            e_veteran = we.knight_edge_of(conn, [cands[3]])
            e_master = we.knight_edge_of(conn, [cands[4]])
            ls_5 = [_kn.lance_strength(conn, c) for c in cands[:5]]
            check("knight_edge_of uses all 5 slugs scaled by lance_strength / LANCE_REF (master > veteran > seasoned > green > hopeless)",
                  abs(e_hopeless - 0.10 * (ls_5[0] / _mp.LANCE_REF)) < 1e-6
                  and abs(e_green - 0.15 * (ls_5[1] / _mp.LANCE_REF)) < 1e-6
                  and abs(e_seasoned - 0.25 * (ls_5[2] / _mp.LANCE_REF)) < 1e-6
                  and abs(e_veteran - 0.35 * (ls_5[3] / _mp.LANCE_REF)) < 1e-6
                  and abs(e_master - 0.45 * (ls_5[4] / _mp.LANCE_REF)) < 1e-6
                  and e_master > e_veteran > e_seasoned > e_green > e_hopeless,
                  f"{e_hopeless} < {e_green} < {e_seasoned} < {e_veteran} < {e_master}")

            # 1 veteran (15 -> 0.35), 5 seasoned (10 -> 0.25), 2 green (6 -> 0.15)
            vals = [15, 10, 10, 10, 10, 10, 6, 6]
            for c, mv in zip(cands, vals):
                conn.execute("MATCH (x:Character {id: $c}) SET x.martial = $m",
                             {"c": c, "m": mv})
                _kn.set_lance_men(conn, c, 3, why="probe_curve")
            e6 = we.knight_edge_of(conn, cands[:6])
            e8 = we.knight_edge_of(conn, cands[:8])
            pts6 = sorted(
                [we.KNIGHT_BAND_PTS[we.knight_martial_band(mv)] * (_kn.lance_strength(conn, c) / _mp.LANCE_REF)
                 for c, mv in zip(cands[:6], vals[:6])],
                reverse=True,
            )
            pts8 = sorted(
                [we.KNIGHT_BAND_PTS[we.knight_martial_band(mv)] * (_kn.lance_strength(conn, c) / _mp.LANCE_REF)
                 for c, mv in zip(cands, vals)],
                reverse=True,
            )
            want6 = sum(pts6)
            want8 = sum(pts8[:6]) + pts8[6] * (6.0 / 7.0) + pts8[7] * (6.0 / 8.0)
            check("first 6 knights contribute full lance-scaled band value",
                  abs(e6 - want6) < 1e-6, f"{e6} vs {want6}")
            check("knights past 6th contribute diminishing lance-scaled edge",
                  abs(e8 - want8) < 1e-6 and e8 > e6, f"{e8} vs {want8}")

            # Pre-curve lance scaling: a 7th knight with a full lance sorts ahead of
            # depleted-lance knights of the same band and counts in the top 6 in full.
            for c in cands[:6]:
                conn.execute("MATCH (x:Character {id: $c}) SET x.martial = 10", {"c": c})
                _kn.set_lance_men(conn, c, 0, why="probe_sort_depleted")
            conn.execute("MATCH (x:Character {id: $c}) SET x.martial = 10", {"c": cands[6]})
            _kn.set_lance_men(conn, cands[6], 4, why="probe_sort_full")
            pts7_sorted = sorted(
                [0.25 * (_kn.lance_strength(conn, c) / _mp.LANCE_REF) for c in cands[:7]],
                reverse=True,
            )
            want7 = sum(pts7_sorted[:6]) + pts7_sorted[6] * (6.0 / 7.0)
            e7 = we.knight_edge_of(conn, cands[:7])
            check("knight_edge_of scales by lance_strength before sorting and the >6 curve",
                  abs(e7 - want7) < 1e-6, f"{e7} vs {want7}")
        finally:
            for c, row_saved in saved_m.items():
                if row_saved:
                    if row_saved[0] is not None:
                        conn.execute("MATCH (x:Character {id: $c}) SET x.martial = $m",
                                     {"c": c, "m": row_saved[0]})
                    conn.execute("MATCH (x:Character {id: $c}) SET x.lance_men = $lm",
                                 {"c": c, "lm": int(row_saved[1])})

    # 2. Manpower: top-title knight banners (Counts included), captive excluded,
    #    riding knights subtracted once via away_banners (no double subtraction)
    p_fort = _kn.seat_fort_of(conn, p_top, holder_cid=pid)
    p_keep = _kn.keep_of_fort(conn, p_fort)
    p_home = p_keep or p_fort

    ros0 = _kn.roster(conn, p_top)
    temp_knights = []
    if len(ros0) < 2 and len(cands) >= 2:
        for c in cands[:2]:
            r_prev = _one(conn, "MATCH (x:Character {id: $c}) RETURN x.roles, coalesce(x.home_id, '')", {"c": c})
            prev_roles = list((r_prev[0] if r_prev else None) or [])
            prev_home = (r_prev[1] if r_prev else "")
            temp_knights.append((c, prev_roles, prev_home))
            conn.execute("MATCH (x:Character {id: $c}) SET x.roles = ['Household Knight'], x.home_id = $h",
                         {"c": c, "h": p_home})
        ros0 = _kn.roster(conn, p_top)
    try:
        k_cids = [k["cid"] for k in ros0]
        if len(k_cids) >= 2:
            mst = _mp.load_state(conn)
            _mp.ensure_all(conn, mst)
            s_full = _mp.sync_strength(conn, mst, p_top, away={})
            kb_full = _mp.knight_banners_of(conn, k_cids)
            kb_rest = _mp.knight_banners_of(conn, k_cids[1:])
            kb_drop = kb_full - kb_rest
            # Capture one knight -> active knights drops by 1 -> strength drops by his lance share
            conn.execute("MATCH (c:Character {id: $c}), (t:TitleNode {id: $t}) "
                         "CREATE (c)-[:PRISONER_OF {war_id: 'probe_k2', since_day: 1, ransom: 100}]->(t)",
                         {"c": k_cids[0], "t": p_top})
            s_cap = _mp.sync_strength(conn, mst, p_top, away={})
            _rows(conn, "MATCH (c:Character {id: $c})-[r:PRISONER_OF]->(:TitleNode) DELETE r",
                  {"c": k_cids[0]})
            check("captive knight reduces top-title strength by his lance banners",
                  s_full - s_cap == kb_drop and kb_drop > 0,
                  f"{s_full} -> {s_cap} (exp -{kb_drop})")
            # Riding knight in a host: knight banners stay out of HostNode.contributions
            # and sync_strength sums only over knights not in away_cids (subtracted once)
            conn.execute(
                "CREATE (h:HostNode {id: 'host_probe_k2', war_id: 'probe_k2', "
                "owner_title: $t, side: 'attacker', banners: 50, knights: $kn, "
                "levy: '[]', commander_cid: '', contributions: '{}', state: 'camped', "
                "loc_id: '', target_loc: '', journey_trip: '', siege_progress: 0, "
                "siege_supply: 0, garrison: 0, created_day: 1, detail: '{}'})",
                {"t": p_top, "kn": json.dumps([k_cids[0]])})
            away_map = _mp.away_banners(conn)
            s_riding = _mp.sync_strength(conn, mst, p_top, away=away_map)
            _rows(conn, "MATCH (h:HostNode {id: 'host_probe_k2'}) DELETE h")
            check("riding knight is excluded via away_cids once (never snapshotted in contributions)",
                  s_full - s_riding == kb_drop,
                  f"{s_full} -> {s_riding} (exp -{kb_drop})")

            # 2b. Knights II K3: lance calibration (LANCE_REF = 7.0) across all readers
            #     (host banners, patrol baseline, road party strength_of, merchant escort)
            #     and mid-war lance loss / demobilisation book balance.
            from db import finance_roads as _fr, travel_events as _te
            check("LANCE_REF is 7.0 in manpower",
                  abs(float(_mp.LANCE_REF) - 7.0) < 1e-9, str(_mp.LANCE_REF))
            k0 = k_cids[0]
            sq_cand = next((c for c in cands if c not in k_cids), None)
            prev_k0 = _one(conn, "MATCH (x:Character {id: $c}) "
                                 "RETURN x.martial, coalesce(x.lance_men, -1), "
                                 "coalesce(x.battles, 0), coalesce(x.last_battle, ''), "
                                 "x.physical_traits",
                           {"c": k0})
            prev_sq = (_one(conn, "MATCH (x:Character {id: $c}) "
                                  "RETURN x.roles, coalesce(x.serves_cid, ''), coalesce(x.home_id, '')",
                            {"c": sq_cand}) if sq_cand else None)
            try:
                # Clear any existing squires on k0 first
                old_sqs = _rows(conn, "MATCH (s:Character) WHERE s.serves_cid = $m "
                                      "RETURN s.id", {"m": k0})
                for (osq,) in old_sqs:
                    conn.execute("MATCH (s:Character {id: $c}) SET s.serves_cid = ''",
                                 {"c": osq})
                # (i) Typical lance: seasoned (martial 10 -> factor 1.0 -> 3.0) + 3 men + squire (1) = 7.0
                if sq_cand:
                    conn.execute("MATCH (s:Character {id: $c}) "
                                 "SET s.roles = ['Squire'], s.serves_cid = $m, s.home_id = $h",
                                 {"c": sq_cand, "m": k0, "h": p_home})
                conn.execute("MATCH (x:Character {id: $c}) SET x.martial = 10", {"c": k0})
                _kn.set_lance_men(conn, k0, 3 if sq_cand else 4, why="probe_typical")
                ls_typ = _kn.lance_strength(conn, k0)
                check("typical lance has lance_strength == LANCE_REF (7.0)",
                      abs(ls_typ - _mp.LANCE_REF) < 1e-6, str(ls_typ))
                b_typ = _mp.knight_banners_of(conn, [k0])
                edge_typ = we.knight_edge_of(conn, [k0])
                p_blob = {"wealth_mult": 1.0, "corruption": 10}
                pat_0 = _fr.baseline(p_blob, 0, 0, 0, conn=conn)
                pat_typ = _fr.baseline(p_blob, 0, [k0], 0, conn=conn)
                rd_typ = _te.strength_of(conn, {"party": {"knights": [k0]}, "tier": 1})
                esc_typ = _mt.escort_loss_mult([k0], conn=conn)
                check("typical lance weighs 10 banners, 0.25 edge, 4 patrol, 7.0 road strength, 1.0 escort",
                      b_typ == _mp.HOUSEHOLD_KNIGHT_BANNERS
                      and abs(edge_typ - we.KNIGHT_BAND_PTS["seasoned"]) < 1e-6
                      and (pat_0 - pat_typ) == 4
                      and abs(rd_typ - (1.0 + _mp.LANCE_REF)) < 1e-6
                      and abs(esc_typ - _mt.escort_loss_mult(1)) < 1e-6,
                      f"banners={b_typ} edge={edge_typ} pat_drop={pat_0 - pat_typ} road={rd_typ} esc={esc_typ}")

                # (ii) Lone green knight: martial 6 (factor 0.8 -> 2.4), 0 men, no squire -> 2.4
                if sq_cand:
                    conn.execute("MATCH (s:Character {id: $c}) SET s.serves_cid = ''",
                                 {"c": sq_cand})
                conn.execute("MATCH (x:Character {id: $c}) SET x.martial = 6", {"c": k0})
                _kn.set_lance_men(conn, k0, 0, why="probe_green")
                ls_grn = _kn.lance_strength(conn, k0)
                b_grn = _mp.knight_banners_of(conn, [k0])
                edge_grn = we.knight_edge_of(conn, [k0])
                pat_grn = _fr.baseline(p_blob, 0, [k0], 0, conn=conn)
                rd_grn = _te.strength_of(conn, {"party": {"knights": [k0]}, "tier": 1})
                esc_grn = _mt.escort_loss_mult([k0], conn=conn)
                check("lone green knight weighs less than a typical lance across all systems",
                      ls_grn < _mp.LANCE_REF
                      and b_grn < b_typ
                      and edge_grn < we.KNIGHT_BAND_PTS["green"]
                      and edge_grn < edge_typ
                      and (pat_0 - pat_grn) < (pat_0 - pat_typ)
                      and rd_grn < rd_typ
                      and esc_grn > esc_typ,
                      f"ls={ls_grn} banners={b_grn} edge={edge_grn} pat_drop={pat_0 - pat_grn} road={rd_grn} esc={esc_grn}")

                # (iii) Veteran four-man lance: martial 14 (factor 1.2 -> 3.6) + 4 men + squire -> 8.6
                if sq_cand:
                    conn.execute("MATCH (s:Character {id: $c}) "
                                 "SET s.roles = ['Squire'], s.serves_cid = $m, s.home_id = $h",
                                 {"c": sq_cand, "m": k0, "h": p_home})
                conn.execute("MATCH (x:Character {id: $c}) SET x.martial = 14", {"c": k0})
                _kn.set_lance_men(conn, k0, 4, why="probe_vet")
                ls_vet = _kn.lance_strength(conn, k0)
                b_vet = _mp.knight_banners_of(conn, [k0])
                edge_vet = we.knight_edge_of(conn, [k0])
                pat_vet = _fr.baseline(p_blob, 0, [k0], 0, conn=conn)
                rd_vet = _te.strength_of(conn, {"party": {"knights": [k0]}, "tier": 1})
                esc_vet = _mt.escort_loss_mult([k0], conn=conn)
                check("veteran four-man lance weighs more than a typical lance across all systems",
                      ls_vet > _mp.LANCE_REF
                      and b_vet > b_typ
                      and edge_vet > we.KNIGHT_BAND_PTS["veteran"]
                      and edge_vet > edge_typ
                      and (pat_0 - pat_vet) > (pat_0 - pat_typ)
                      and rd_vet > rd_typ
                      and esc_vet < esc_typ,
                      f"ls={ls_vet} banners={b_vet} edge={edge_vet} pat_drop={pat_0 - pat_vet} road={rd_vet} esc={esc_vet}")

                # (iv) Mid-war lance loss & demobilisation book balance:
                # Muster a host with k0 riding and levy contributions only; k0 loses
                # men mid-war; live host_banners and knight_edge_of drop immediately;
                # after _make_peace demobilisation restores only levy and
                # TitleNode.military_strength equals manpower.sync_strength with zero drift.
                s_pre_war = _mp.sync_strength(conn, mst, p_top, away={})
                kb_before = _mp.knight_banners_of(conn, k_cids)
                kb_without_k0 = _mp.knight_banners_of(conn, k_cids[1:])
                levy_commit = min(20, max(1, s_pre_war - kb_before))
                conn.execute(
                    "CREATE (w:WarNode {id: 'war_probe_k3', cb: 'cb_border_raid', "
                    "attacker_title: $a, defender_title: $d, goal_title: $d, "
                    "claimant_cid: '', started_day: 1, ended_day: 0, status: 'raging', "
                    "outcome: '', score: 0, holy: false, tier: 'B', detail: '{}'})",
                    {"a": p_top, "d": p_top})
                conn.execute(
                    "CREATE (h:HostNode {id: 'host_probe_k3_atk', war_id: 'war_probe_k3', "
                    "owner_title: $t, side: 'attacker', banners: $b, knights: $kn, "
                    "levy: '[]', commander_cid: '', contributions: $con, state: 'camped', "
                    "loc_id: '', target_loc: '', journey_trip: '', siege_progress: 0, "
                    "siege_supply: 0, garrison: 0, created_day: 1, detail: '{}'})",
                    {"t": p_top, "b": levy_commit, "kn": json.dumps([k0]),
                     "con": json.dumps({p_top: levy_commit})})
                conn.execute(
                    "MATCH (t:TitleNode {id: $t}) "
                    "SET t.military_strength = $m",
                    {"t": p_top,
                     "m": s_pre_war - levy_commit - (kb_before - kb_without_k0)})
                h_mid = we._hosts_of(conn, "war_probe_k3")["attacker"]
                hb_before = we.host_banners(conn, h_mid)
                ke_before = we.knight_edge_of(conn, [k0])
                _kn.set_lance_men(conn, k0, 1, why="probe_midwar_loss")
                hb_after = we.host_banners(conn, h_mid)
                ke_after = we.knight_edge_of(conn, [k0])
                check("mid-war lance loss reduces live host_banners and knight_edge_of immediately",
                      hb_after < hb_before and ke_after < ke_before,
                      f"banners {hb_before}->{hb_after}, edge {ke_before:.4f}->{ke_after:.4f}")

                # (v) Lost battle costs surviving knight 0..2 lance men (keyed, idempotent on last_battle)
                loss_bkey = next(
                    f"bat_k3_{idx}" for idx in range(50)
                    if int(we.h01(f"knight_battle_lance|war_probe_k3|bat_k3_{idx}|{k0}") * 3) > 0
                )
                exp_loss = int(we.h01(f"knight_battle_lance|war_probe_k3|{loss_bkey}|{k0}") * 3)
                conn.execute(
                    "MATCH (x:Character {id: $c}) SET x.battles = 1, x.last_battle = ''",
                    {"c": k0},
                )
                _kn.set_lance_men(conn, k0, 4, why="probe_pre_battle_loss")
                res_lb1 = we._knight_post_battle(conn, k0, "war_probe_k3", loss_bkey, won=False)
                men_after_lb1 = _kn.lance_men(conn, k0)
                res_lb2 = we._knight_post_battle(conn, k0, "war_probe_k3", loss_bkey, won=False)
                men_after_lb2 = _kn.lance_men(conn, k0)
                check("lost battle deducts keyed 0..2 lance_men once and is idempotent on replay",
                      1 <= exp_loss <= 2
                      and res_lb1.get("lance_lost") == exp_loss
                      and men_after_lb1 == 4 - exp_loss
                      and res_lb2.get("lance_lost") == 0
                      and men_after_lb2 == men_after_lb1,
                      f"exp={exp_loss} res1={res_lb1} men1={men_after_lb1} res2={res_lb2} men2={men_after_lb2}")

                w_row = {"id": "war_probe_k3", "cb": "cb_border_raid",
                         "attacker_title": p_top, "defender_title": p_top,
                         "goal_title": p_top, "claimant_cid": "",
                         "started_day": 1, "status": "raging", "score": 0,
                         "holy": False, "detail": "{}"}
                we._make_peace(conn, w_row, "white", 10, [])
                s_post_peace = int(_one(conn, "MATCH (t:TitleNode {id: $t}) "
                                              "RETURN coalesce(t.military_strength, 0)",
                                        {"t": p_top})[0])
                s_expected = _mp.sync_strength(conn, _mp.load_state(conn), p_top)
                _rows(conn, "MATCH (h:HostNode {id: 'host_probe_k3_atk'}) DELETE h")
                _rows(conn, "MATCH (w:WarNode {id: 'war_probe_k3'}) DELETE w")
                _rows(conn, "MATCH (:TitleNode)-[r:TRUCE_WITH]->(:TitleNode) "
                            "WHERE r.until_day = $u DELETE r",
                      {"u": 10 + we.war_catalog.get("cb_border_raid")["truce_days"]})
                check("mid-war lance loss does not drift military_strength after demobilisation",
                      s_post_peace == s_expected,
                      f"post_peace={s_post_peace} vs sync_strength={s_expected}")
            finally:
                for (osq,) in old_sqs:
                    conn.execute("MATCH (s:Character {id: $c}) SET s.serves_cid = $m",
                                 {"c": osq, "m": k0})
                if sq_cand and prev_sq:
                    conn.execute("MATCH (s:Character {id: $c}) "
                                 "SET s.roles = $r, s.serves_cid = $sv, s.home_id = $h",
                                 {"c": sq_cand, "r": list(prev_sq[0] or []),
                                  "sv": prev_sq[1] or "", "h": prev_sq[2] or ""})
                if prev_k0:
                    if prev_k0[0] is not None:
                        conn.execute("MATCH (x:Character {id: $c}) SET x.martial = $m",
                                     {"c": k0, "m": int(prev_k0[0])})
                    conn.execute(
                        "MATCH (x:Character {id: $c}) "
                        "SET x.lance_men = $n, x.battles = $nb, "
                        "    x.last_battle = $lb, x.physical_traits = $pt",
                        {
                            "c": k0,
                            "n": int(prev_k0[1]),
                            "nb": int(prev_k0[2] or 0),
                            "lb": prev_k0[3] or "",
                            "pt": list(prev_k0[4] or []),
                        },
                    )
            _mp.sync_strength(conn, mst, p_top, away={})

            # 3. War muster_ids + duty filter (patrol, escort, captive, riding blocked)
            _wa.configure(conn)
            fstate = _fe._load_state(conn)
            mil = _fm.military_of(fstate, p_top, "Count")
            mil.pop("muster_ids", None)
            mil["patrol_cids"] = [k_cids[0]]
            mil["patrol"] = 1
            _fe._save_state(conn, fstate)
            default_m = we.muster_ids_of(conn, p_top)
            check("default muster_ids includes hall knights and excludes patrol knight",
                  k_cids[0] not in default_m and k_cids[1] in default_m,
                  str(default_m))
            res_m = we.set_muster_ids(conn, [k_cids[0], k_cids[1]], p_top)
            check("set_muster_ids blocks knight on patrol and keeps hall knight",
                  res_m.get("ok") is True
                  and res_m.get("active_muster_ids") == [k_cids[1]],
                  str(res_m))
            picked_kn = we._levy_for(conn, "probe_k2", {p_top: 100},
                                     roles=we.KNIGHT_ROLES, cap=we.KNIGHTS_HOST_CAP,
                                     salt="knights")
            check("_levy_for drafts the player's muster_ids selection",
                  picked_kn == [k_cids[1]], str(picked_kn))
            ov = _wa.war_overview()
            check("war_overview surfaces muster_ids",
                  ov.get("muster_ids") == [k_cids[1]], str(ov.get("muster_ids")))

            # 4. Road knights: party_cids, remove_from_party, duty filter, companion cap independence
            j_row = {"char_id": pid, "v": 2,
                     "party": {"leader": pid, "companions": ["comp_1"],
                               "knights": [k_cids[1]], "guards": ["grd_1"]}}
            check("journey_runtime.party_cids includes party['knights']",
                  _jr.party_cids(j_row) == [pid, "comp_1", k_cids[1], "grd_1"])
            _jr.remove_from_party(j_row, k_cids[1])
            check("journey_runtime.remove_from_party removes from party['knights']",
                  k_cids[1] not in j_row["party"]["knights"])
            _ta._conn = conn
            pa = _ta._pa()
            pa._conn = conn
            roster = _ta._fort_roster(p_fort) if p_fort else []
            seat_kn = [x["cid"] for x in _ta._seat_knights(pid)]
            seat_comp = [x.get("cid", x.get("id")) for x in _ta._seat_companions(pa, pid, roster)]
            check("travel_api._seat_knights offers hall knights and blocks patrol knight",
                  k_cids[1] in seat_kn and k_cids[0] not in seat_kn, str(seat_kn))
            check("travel_api._seat_companions excludes sworn knights",
                  all(kc not in seat_comp for kc in k_cids), str(seat_comp))

            # 5. Active train escort clamp when a knight is removed from escort_cids
            fstate = _fe._load_state(conn)
            mil = _fm.military_of(fstate, p_top, "Count")
            mil["patrol_cids"] = []
            mil["patrol"] = 0
            mil["escort_cids"] = [k_cids[0]]
            mil["escort"] = 1
            _fe._save_state(conn, fstate)
            cap_loc = _one(conn, "MATCH (t:TitleNode {id: $t})-[:CAPITAL_LOCATION]->"
                                 "(l:LocationNode) RETURN l.id ORDER BY l.id LIMIT 1",
                           {"t": p_top})
            orig_c = cap_loc[0] if cap_loc else "loc_county_1"
            train_j = [{
                "kind": _mt.KIND, "trip_id": "train_probe_k2", "v": 2,
                "last_day": 0, "leg_index": 0, "minutes_done": 0,
                "itinerary": [{"m0": 0, "m1": 60, "road": "king", "stop": {"type": "camp"}}],
                "leg_counties": [[orig_c]],
                "cargo": {"good": "grain", "lots": 1, "value_d": 100,
                          "origin_county": orig_c, "dest_county": orig_c,
                          "sponsor_cid": pid, "escort": 2},
            }]
            _mt.clamp_train_escorts(conn, state=fstate, journeys=train_j)
            check("train escort clamps to remaining escort_cids count (2 -> 1)",
                  train_j[0]["cargo"]["escort"] == 1,
                  str(train_j[0]["cargo"]["escort"]))
            mil["escort_cids"] = []
            mil["escort"] = 0
            _fe._save_state(conn, fstate)
            _mt.clamp_train_escorts(conn, state=fstate, journeys=train_j)
            check("recalling the last escort knight clamps active train escort to 0",
                  train_j[0]["cargo"]["escort"] == 0,
                  str(train_j[0]["cargo"]["escort"]))
    finally:
        for c, prev_roles, prev_home in temp_knights:
            conn.execute("MATCH (x:Character {id: $c}) SET x.roles = $r, x.home_id = $h",
                         {"c": c, "r": prev_roles, "h": prev_home})


def section_o(conn, we, snap):
    """M2b texture: war-talk seeding gate (interval-based, replay-safe).
    Full beat creation needs a boot-staffed fort; here we assert the gate,
    the graceful empty-roster path, and chance-key sanity."""
    print("O. war-talk seeding gate")
    world_restore(conn, snap)
    we._configured["done"] = False
    d0 = _today(conn)
    _init_cursor(conn, we, d0)
    import datetime as _dt
    day = _dt.date.fromordinal(d0 + 40)
    fort = _one(conn, "MATCH (f:LocationNode) WHERE f.type = 'Fortification' "
                      "RETURN f.id ORDER BY f.id LIMIT 1")[0]
    check("no war, no war-talk",
          we.seed_war_talk(conn, fort, day, [], None) == 0)
    ctx = we.WarContext(conn, d0)
    pairs = _live_pairs(we, conn, ctx)
    if not pairs:
        check("war-talk fixture (skipped)", True)
        return
    # Epic W2a (2026-12-07): wars touching the player's own realm bypass the distant-word
    # delay in war_engine.context_block; pick a foreign pair to test distant word travel.
    _pid_o = we._player_and_titles(conn)[0]
    _pr_o = ctx.realm_of_character(_pid_o) if _pid_o else None
    far_pairs = [(x, y) for (x, y) in pairs
                 if _pr_o not in (ctx.realm_top(x), ctx.realm_top(y))]
    a, b = (far_pairs or pairs)[0]
    war = _craft_war(conn, we, "cb_border_raid", a, b, b, "", d0 + 1)
    det = json.loads(war["detail"])
    heard = int(det["delivery_day"]) + 3
    early = _dt.date.fromordinal(heard - 2)
    check("no talk before the word arrives",
          we.seed_war_talk(conn, fort, early, [], None) == 0)
    hit_day = next((d for d in range(heard, heard + 30)
                    if we.h01(f"{fort}|{_dt.date.fromordinal(d).isoformat()}"
                              f"|war_talk") < we.WAR_TALK_CHANCE), None)
    check("the chance key rolls hot within a month", hit_day is not None)
    if hit_day:
        made = we.seed_war_talk(conn, fort,
                                _dt.date.fromordinal(hit_day), [], None)
        check("empty roster degrades to silence, not a crash", made == 0)
    # the war_news verb rides the same maturity gate (M2b texture)
    from db import drama_actions as da
    check("war_news stays dark before the word arrives",
          not da._war_talk_live(conn))
    conn.execute("MATCH (g:GameState) SET g.current_date = $d",
                 {"d": _dt.date.fromordinal(heard + 1)})
    check("war_news gate opens once the word has travelled",
          da._war_talk_live(conn))
    res = da.resolve_verb(conn, {"id": "probe_p", "name": "Probe"},
                          {"id": "probe_n", "name": "A traveller"},
                          "war_news", "", fort)
    check("war_news resolves to a ledger fact",
          bool(res.get("ok")) and "wars upon" in (res.get("canned_speech") or ""),
          str(res.get("canned_speech"))[:80])
    world_restore(conn, snap)


def _opinion_of(conn, a, b):
    r = _one(conn, "MATCH (a:Character {id: $a})-[o:OPINION_OF]->"
                   "(b:Character {id: $b}) RETURN o.score", {"a": a, "b": b})
    return int(r[0]) if r and r[0] is not None else 0


def section_p(conn, we, snap):
    """M5: the summons loop — instrument, answers, and the muster's honor."""
    print("P. the summons (M5)")

    def fresh_war():
        world_restore(conn, snap)
        we._configured["done"] = False
        d0 = _today(conn)
        _init_cursor(conn, we, d0)
        ctx = we.WarContext(conn, d0)
        prow = _one(conn, "MATCH (p:Character) WHERE 'Player' IN p.roles "
                          "RETURN p.id LIMIT 1")
        pid = prow[0]
        p_top = ctx.realm_of_character(pid)
        pairs = _live_pairs(we, conn, ctx)
        fix = next(((x, y) for x, y in pairs
                    if p_top in (ctx.realm_top(x), ctx.realm_top(y))), None)
        if not fix:
            return None
        a, b = fix
        war = _craft_war(conn, we, "cb_border_raid", a, b, b, "", d0 + 1)
        det = json.loads(war["detail"])
        return {"war": war, "det": det, "d0": d0, "pid": pid, "ctx": ctx,
                "top": war["attacker_title"]
                if (det.get("summons") or {}).get("side") == "attacker"
                else war["defender_title"]}

    st = fresh_war()
    if not st or not st["det"].get("summons"):
        check("summons fixture (skipped: no player-realm pair or summons)",
              bool(st) and False if st else True,
              str((st or {}).get("det", {}).get("summons")))
        world_restore(conn, snap)
        return
    summ = st["det"]["summons"]
    check("declaring the liege's war serves the player a summons",
          bool(summ.get("due")) and bool(summ.get("title")), str(summ))
    lid = summ.get("letter")
    if lid:
        blob = json.loads(_one(conn, "MATCH (i:ItemNode {id: $id}) "
                                     "RETURN i.blob", {"id": lid})[0])
        check("the instrument is sealed and bound to the war",
              blob.get("instrument") == "summons"
              and blob.get("war_ref") == st["war"]["id"]
              and blob.get("seal") == "liege")
    else:
        check("instrument letter (skipped: post disabled)", True)
    my_title = summ["title"]

    def strength_of(t):
        return int(_one(conn, "MATCH (x:TitleNode {id: $t}) RETURN "
                              "coalesce(x.military_strength, 0)",
                        {"t": t})[0])

    def gold_of(t):
        return int(_one(conn, "MATCH (x:TitleNode {id: $t}) RETURN "
                              "coalesce(x.gold, 0)", {"t": t})[0])

    # --- beg off: coin moves, banners stay --------------------------------
    g_mine, g_top = gold_of(my_title), gold_of(st["top"])
    s_mine = strength_of(my_title)
    res = we.player_answer(conn, "beg_off")
    check("scutage is accepted", bool(res.get("ok")), str(res))
    check("the county pays and the liege pockets",
          gold_of(my_title) < g_mine and gold_of(st["top"]) > g_top)
    check("answering twice is refused",
          not we.player_answer(conn, "answer_call").get("ok"))
    for d in range(st["d0"] + 1, st["d0"] + 2 + we.MUSTER_DAYS_ATK):
        we.daily_pass(conn, d, [])
    check("bought-off banners never leave the fields",
          strength_of(my_title) == s_mine)

    # --- answer the call: banners march -----------------------------------
    st = fresh_war()
    my_title = st["det"]["summons"]["title"]
    s_mine = strength_of(my_title)
    from db import manpower as _mp_p5
    _p_top5, _p_cids5_pre, _ = _mp_p5._player_top_knight_cids(conn)
    _kn_pre5 = (_mp_p5.knight_banners_of(conn, _p_cids5_pre)
                if my_title == _p_top5 else 0)
    we.player_answer(conn, "answer_call")
    for d in range(st["d0"] + 1, st["d0"] + 2 + we.MUSTER_DAYS_ATK):
        we.daily_pass(conn, d, [])
    _, _p_cids5_post, _ = _mp_p5._player_top_knight_cids(conn)
    _kn_post5 = (_mp_p5.knight_banners_of(conn, _p_cids5_post)
                 if my_title == _p_top5 else 0)
    _kn_deduct5 = max(0, _kn_pre5 - _kn_post5)
    expected = int(max(0, s_mine - _kn_pre5) * we.COMMIT_FULL)
    check("the call empties your fields by the full share",
          strength_of(my_title) == s_mine - expected - _kn_deduct5,
          f"{s_mine} -> {strength_of(my_title)} (exp -{expected} levy, -{_kn_deduct5} knights)")
    hosts = we._hosts_of(conn, st["war"]["id"])
    side_host = hosts.get(st["det"]["summons"]["side"])
    con = json.loads(side_host["contributions"]) if side_host else {}
    check("your banners stand in the host's ledger",
          con.get(my_title) == expected)

    # answering the call wills the muster arc at the player's own hall
    tid = we._will_war_thread(conn, "muster_thread", st["d0"] + 2)
    if tid:
        tmpl = _one(conn, "MATCH (e:EventNode {id: $id}) "
                          "RETURN e.template_key, e.type", {"id": tid})
        check("the muster arc is pinned at the player's fort",
              tmpl and tmpl[0] == "muster_thread"
              and tmpl[1] == "drama_thread", str(tmpl))
    else:
        check("muster arc (skipped: hall thin or thread-capped)", True)

    # --- refuse: the liege remembers ---------------------------------------
    st = fresh_war()
    liege = st["ctx"].ruler_of(st["top"])
    op0 = _opinion_of(conn, liege, st["pid"])
    we.player_answer(conn, "refuse")
    check("refusal costs the liege's regard",
          _opinion_of(conn, liege, st["pid"]) == max(-100,
                                                     op0 + we.REFUSE_OPINION),
          f"{op0} -> {_opinion_of(conn, liege, st['pid'])}")

    # --- silence: marked once, at the muster -------------------------------
    st = fresh_war()
    liege = st["ctx"].ruler_of(st["top"])
    op0 = _opinion_of(conn, liege, st["pid"])
    my_title = st["det"]["summons"]["title"]
    s_mine = strength_of(my_title)
    for d in range(st["d0"] + 1, st["d0"] + 4 + we.MUSTER_DAYS_ATK):
        we.daily_pass(conn, d, [])
    check("silence keeps the banners home",
          strength_of(my_title) == s_mine)
    check("and the liege marks it, once",
          _opinion_of(conn, liege, st["pid"]) == max(-100,
                                                     op0 + we.SILENT_OPINION))
    check("a nonsense answer is refused",
          not we.player_answer(conn, "surrender_everything").get("ok"))

    # --- answering face-to-face: the drama verb routes to player_answer ----
    st = fresh_war()
    from db import drama_actions as da
    # a stand-in marshal to take the answer
    mrow = _one(conn, "MATCH (c:Character) WHERE NOT 'Player' IN c.roles "
                      "AND coalesce(c.is_dead, false) = false "
                      "RETURN c.id, c.roles ORDER BY c.id LIMIT 1")
    if mrow:
        m_cid, m_roles = mrow[0], list(mrow[1] or [])
        conn.execute("MATCH (c:Character {id: $c}) SET c.roles = $r",
                     {"c": m_cid, "r": ["Marshal"]})
        # Papers known on arrival (2026-10-19): the summons is urgent and
        # comes by the courier's hand; until its letter reaches the lord he
        # cannot answer it to anyone.
        from db import post_engine as _pe_w
        s_lid = (st["det"].get("summons") or {}).get("letter") \
            or (we.summons_state(conn) or {}).get("letter") or ""
        if s_lid:
            check("no summons chip while its letter has not reached him",
                  not da._summons_answerable(conn, m_cid))
            _l = _pe_w.load_letter(conn, s_lid)
            if _l is not None:
                _pe_w._give_item(conn, s_lid, st["pid"])
                _pe_w.set_state(conn, _l, "read")      # handed over and opened
        check("the summons chip needs a herald or marshal to answer to",
              da._summons_answerable(conn, m_cid)
              and not da._summons_answerable(conn, st["pid"]))
        my_title = st["det"]["summons"]["title"]
        s_mine = strength_of(my_title)
        res = da.resolve_verb(conn, {"id": st["pid"], "name": "You"},
                              {"id": m_cid, "name": "Marshal"},
                              "answer_call", "", st["top"])
        check("answering to the marshal is honored by the ledger",
              res.get("ok") and "summons" in (res.get("applied") or ""),
              str(res.get("applied")))
        check("and the same answer cannot be given twice",
              not da.resolve_verb(conn, {"id": st["pid"], "name": "You"},
                                  {"id": m_cid, "name": "Marshal"},
                                  "refuse", "", st["top"]).get("ok"))
        conn.execute("MATCH (c:Character {id: $c}) SET c.roles = $r",
                     {"c": m_cid, "r": m_roles})
    else:
        check("summons verb fixture (skipped: no NPC)", True)
    world_restore(conn, snap)


def section_l(conn, we, snap):
    """M3: named fates — cranked rates so a short war is decisive. Runs
    LAST: drained deaths are permanent in this throwaway copy."""
    print("L. named fates (M3)")
    from db import death_engine as de_mod
    world_restore(conn, snap)
    we._configured["done"] = False
    d0 = _today(conn)
    _init_cursor(conn, we, d0)
    ctx = we.WarContext(conn, d0)
    pairs = _live_pairs(we, conn, ctx)
    if not pairs:
        check("fates fixture (skipped)", True)
        return
    # the strongest pair: fates roll per named soul, so a war between two
    # thin realms (a handful of named men) can lose none by chance
    a, b = max(pairs, key=lambda ab: (ctx.strength(ab[0]) + ctx.strength(ab[1]),
                                      ab))
    old = (we.FATE_KNIGHT_DEAD, we.FATE_KNIGHT_CAPTURED,
           we.FATE_LEVY_DEAD, we.FATE_WINNER_DEAD)
    we.FATE_KNIGHT_DEAD, we.FATE_KNIGHT_CAPTURED = 0.35, 0.35
    we.FATE_LEVY_DEAD, we.FATE_WINNER_DEAD = 0.6, 0.25
    try:
        war = _craft_war(conn, we, "cb_border_raid", a, b, b, "", d0 + 1)
        for d in range(d0 + 1, d0 + 24):
            we.daily_pass(conn, d, [])
        hosts0 = we._hosts_of(conn, war["id"])
        named0 = {s: (json.loads(h["knights"] or "[]"),
                      json.loads(h["levy"] or "[]"))
                  for s, h in hosts0.items()}
        total0 = sum(len(k) + len(v) for k, v in named0.values())
        if total0 == 0:
            check("fates (skipped: no named souls mustered)", True)
            return
        battles = 0
        end = d0 + 24
        for d in range(d0 + 24, d0 + 120):
            we.daily_pass(conn, d, [])
            end = d
            st = _one(conn, "MATCH (w:WarNode {id: $id}) RETURN w.status",
                      {"id": war["id"]})
            battles = len(_rows(conn, "MATCH (e:EventNode) WHERE e.type = "
                                      "'war_event' AND e.template_key = "
                                      "'war_battle' AND e.subject_id = $w "
                                      "RETURN e.id", {"w": war["id"]}))
            if battles >= 2 or (st and st[0] == "ended"):
                break
        if battles == 0:
            check("fates (skipped: no battle in the window)", True)
            return
        hosts1 = we._hosts_of(conn, war["id"])
        total1 = sum(len(json.loads(h["knights"] or "[]"))
                     + len(json.loads(h["levy"] or "[]"))
                     for h in hosts1.values())
        check("battle-weeks thin the named ranks", total1 < total0,
              f"{total0} -> {total1} over {battles} battles")
        pris = _rows(conn, "MATCH (c:Character)-[p:PRISONER_OF]->"
                           "(t:TitleNode) WHERE p.war_id = $w "
                           "RETURN c.id, coalesce(p.ransom, 0)",
                     {"w": war["id"]})
        pend = _one(conn, "MATCH (g:GameState) RETURN "
                          "coalesce(g.pending_deaths, '')")
        had_pending = bool(pend and pend[0])
        check("fates produced captives and/or death-queue entries",
              bool(pris) or had_pending,
              f"prisoners={len(pris)} pending={had_pending}")
        if pris:
            check("captives carry a ransom", all(int(r) > 0 for _c, r in pris))
        # the tick's drain lands the queued deaths — funerals and all
        de_mod.process_pending_deaths(conn)
        dead = _rows(conn, "MATCH (c:Character) WHERE c.death_cause = 'war' "
                           "RETURN c.id")
        if had_pending:
            check("queued war deaths land as real deaths", len(dead) > 0,
                  str(len(dead)))
            check("the dead do not come home",
                  all(d_[0] not in we.away_cids(conn) for d_ in dead))
        else:
            check("war deaths (none queued this window)", True)
        # peace releases and settles
        keys = ("id", "cb", "attacker_title", "defender_title", "goal_title",
                "claimant_cid", "started_day", "status", "score", "holy",
                "detail")
        r = _one(conn, "MATCH (w:WarNode {id: $id}) RETURN w.id, w.cb, "
                       "w.attacker_title, w.defender_title, w.goal_title, "
                       "w.claimant_cid, w.started_day, w.status, w.score, "
                       "w.holy, w.detail", {"id": war["id"]})
        wdict = dict(zip(keys, r))
        if wdict["status"] != "ended":
            we._make_peace(conn, wdict, "attacker", end + 1, [])
        left = _rows(conn, "MATCH (:Character)-[p:PRISONER_OF]->"
                           "(:TitleNode) WHERE p.war_id = $w RETURN p",
                     {"w": war["id"]})
        check("peace frees every prisoner of this war", not left)
    finally:
        (we.FATE_KNIGHT_DEAD, we.FATE_KNIGHT_CAPTURED,
         we.FATE_LEVY_DEAD, we.FATE_WINNER_DEAD) = old
        world_restore(conn, snap)


def section_m(conn, we, snap):
    """M4: the stance provider — war closes the border, peace reopens it."""
    print("M. stance: war closes borders")
    world_restore(conn, snap)
    we._configured["done"] = False
    d0 = _today(conn)
    _init_cursor(conn, we, d0)
    ctx = we.WarContext(conn, d0)
    pairs = _live_pairs(we, conn, ctx)
    if not pairs:
        check("stance fixture (skipped)", True)
        return
    # travel_model.realm_stance passes Kingdom LocationNode ids (kingdom_of),
    # not raw stripped title ids (title_liege -> loc_kingdom_0; a liegeless
    # count/duke -> his capital's containing Kingdom, 2355a8c6).
    _kloc_cache = {}

    def _kingdom_loc(tid):
        top = ctx.realm_top(tid)
        if top in _kloc_cache:
            return _kloc_cache[top]
        loc = top[6:] if top.startswith("title_") else top
        r = _one(conn, "MATCH (k:LocationNode {id: $k}) "
                       "WHERE k.type = 'Kingdom' RETURN k.id", {"k": loc})
        if not r:
            r = _one(conn, "MATCH (t:TitleNode {id: $t})-[:CAPITAL_LOCATION]->"
                           "(k:LocationNode) WHERE k.type = 'Kingdom' "
                           "RETURN k.id ORDER BY k.id LIMIT 1", {"t": top})
        if not r:
            r = _one(conn, "MATCH (t:TitleNode {id: $t})-[:CAPITAL_LOCATION]->"
                           "(c:LocationNode)<-[:CONTAINS*1..5]-(k:LocationNode) "
                           "WHERE k.type = 'Kingdom' "
                           "RETURN k.id ORDER BY k.id LIMIT 1", {"t": top})
        _kloc_cache[top] = r[0] if r else loc
        return _kloc_cache[top]

    pick = next(((x, y, _kingdom_loc(x), _kingdom_loc(y))
                 for x, y in pairs
                 if _kingdom_loc(x) != _kingdom_loc(y)), None)
    if not pick:
        check("stance fixture (skipped: no cross-kingdom pair)", True)
        return
    a, b, la, lb = pick
    check("peacetime falls through to the season's temper",
          we.stance(conn, la, lb, "spring") is None)
    war = _craft_war(conn, we, "cb_border_raid", a, b, b, "", d0 + 1)
    check("war closes the border, both ways",
          we.stance(conn, la, lb, "spring") == "closed"
          and we.stance(conn, lb, la, "spring") == "closed",
          f"a={a}->{la} b={b}->{lb}")
    check("bystander borders stay their own business",
          we.stance(conn, la, "somewhere_else", "spring") is None)
    we._make_peace(conn, war, "white", d0 + 2, [])
    check("peace reopens the road",
          we.stance(conn, la, lb, "spring") is None)
    world_restore(conn, snap)


def section_n(conn, we, snap):
    """M4-lite: a Tier-A war's host marches, bleeds, and arrives."""
    print("N. the march (Tier A)")
    world_restore(conn, snap)
    we._configured["done"] = False
    d0 = _today(conn)
    _init_cursor(conn, we, d0)
    ctx = we.WarContext(conn, d0)
    prow = _one(conn, "MATCH (p:Character) WHERE 'Player' IN p.roles "
                      "RETURN p.id LIMIT 1")
    p_top = ctx.realm_of_character(prow[0]) if prow else None
    pairs = _live_pairs(we, conn, ctx)
    fix = next(((x, y) for x, y in pairs
                if p_top in (ctx.realm_top(x), ctx.realm_top(y))), None)
    if not fix:
        check("march fixture (skipped: player's realm not pair-able)", True)
        return
    a, b = fix
    war = _craft_war(conn, we, "cb_border_raid", a, b, b, "", d0 + 1)
    tier = _one(conn, "MATCH (w:WarNode {id: $id}) RETURN w.tier",
                {"id": war["id"]})
    check("a war on the player's realm is Tier A", tier and tier[0] == "A",
          str(tier))
    end = d0 + 1 + we.MUSTER_DAYS_ATK + 2
    for d in range(d0 + 1, end + 1):
        we.daily_pass(conn, d, [])
    ha = we._hosts_of(conn, war["id"]).get("attacker")
    if not ha:
        check("march (skipped: no attacker host)", True)
        world_restore(conn, snap)
        return
    check("the attacker's host takes the road", ha["state"] == "marching",
          ha["state"])
    det = json.loads(ha["detail"] or "{}")
    headless = not ha["journey_trip"]
    if headless:
        check("headless march runs on the ledger ETA",
              int(det.get("march_eta") or 0) > end, str(det.get("march_eta")))
    banners_mid = int(ha["banners"])
    # march to (past) arrival
    for d in range(end + 1, end + we.MARCH_FALLBACK_DAYS + 3):
        we.daily_pass(conn, d, [])
    ha2 = we._hosts_of(conn, war["id"]).get("attacker")
    check("the road eats banners (attrition, guarded)",
          int(ha2["banners"]) < banners_mid,
          f"{banners_mid} -> {ha2['banners']}")
    if headless:
        # M7: arrival flows straight into the investment — the host that
        # reaches the goal sits DOWN before it, same day.
        check("the host arrives and sits down before the prize",
              ha2["state"] in ("camped", "besieging")
              and bool(ha2["loc_id"]),
              f"{ha2['state']}@{ha2['loc_id']}")
        ev = _one(conn, "MATCH (e:EventNode) WHERE e.type = 'war_event' AND "
                        "e.template_key = 'war_arrival' AND "
                        "e.subject_id = $w RETURN e.id", {"w": war["id"]})
        check("the arrival made news", bool(ev))
    world_restore(conn, snap)


# ---------------------------------------------------------------------------
# V. Battle Model v2 — the pure math, swept (M6). No fixtures, no writes:
# battle_math is deliberately conn-free so this section can hammer it.
# ---------------------------------------------------------------------------

def section_v(conn, we, snap):
    print("V. battle model v2 (pure sweep + armed deferral)")
    import itertools
    ratios = ((1000, 1000), (2000, 1000), (3000, 1000), (1000, 2000),
              (500, 1500))
    edges = ((0.0, 0.75), (2.0, 0.75), (0.0, 4.75), (3.33, 0.0))
    wars = [f"probe_v_w{i}" for i in range(4)]
    days = [7 * k for k in range(1, 26)]
    ok = {"range": True, "sum": True, "sign": True, "caps": True}
    reps = {}
    for (ba, bd), (ea, ed), w, d in itertools.product(ratios, edges,
                                                      wars, days):
        rep = we.battle_math(w, d, ba, bd, ea, ed)
        reps[(ba, bd, ea, ed, w, d)] = json.dumps(rep, sort_keys=True)
        step, raw = rep["step"], rep["raw"]
        if not (-we.STEP_CLAMP <= step <= we.STEP_CLAMP):
            ok["range"] = False
        if abs(sum(p["m"] for p in rep["phases"]) - raw) > 1e-6:
            ok["sum"] = False
        if abs(raw) >= 0.75 and step != 0 and (step > 0) != (raw > 0):
            ok["sign"] = False
        lb, lp, lc = we.TIERB_CAS_LOSER
        bump = we.ROUT_CAS_LOSER if rep["rout"] else 0.0
        lf = min(lc + bump, lb + lp * abs(step) + bump)
        wb, wp, wc = we.TIERB_CAS_WINNER
        wf = min(wc, wb + wp * abs(step))
        if rep["rout"]:
            wf = max(0.01, wf + we.ROUT_CAS_WINNER)
        if not (0.0 <= lf <= lc + we.ROUT_CAS_LOSER + 1e-9
                and 0.0 < wf <= wc + 1e-9):
            ok["caps"] = False
    check("step stays in today's envelope", ok["range"])
    check("phases sum to the raw margin", ok["sum"])
    check("winner sign follows the margin", ok["sign"])
    check("casualty fractions bounded", ok["caps"])
    check("the sweep replays byte-equal", all(
        json.dumps(we.battle_math(w, d, ba, bd, ea, ed), sort_keys=True)
        == blob for (ba, bd, ea, ed, w, d), blob in reps.items()))

    stat_wars = [f"probe_v_s{i}" for i in range(10)]
    routs_par = routs_lop = bat_par = 0
    deltas = []
    for w in stat_wars:
        for d in days:
            r_par = we.battle_math(w, d, 1000, 1000, 0.0, 0.0)
            r_lop = we.battle_math(w, d, 3000, 1000, 0.0, 0.0)
            routs_par += 1 if r_par["rout"] else 0
            routs_lop += 1 if r_lop["rout"] else 0
            bat_par += 1 if abs(r_par["step"]) >= we.BATTLE_STEP_MIN else 0
            r_cmd = we.battle_math(w, d, 2000, 2000,
                                   10.0 / we.MARTIAL_DIV, 0.0)
            r_base = we.battle_math(w, d, 2000, 2000, 0.0, 0.0)
            deltas.append(r_cmd["raw"] - r_base["raw"])
    n = len(stat_wars) * len(days)
    check("rout rare at parity", routs_par / n <= 0.05, f"{routs_par}/{n}")
    check("rout real when lopsided", 0.03 <= routs_lop / n <= 0.30,
          f"{routs_lop}/{n}")
    check("parity battle share sane", 0.10 <= bat_par / n <= 0.45,
          f"{bat_par}/{n}")
    mean_d = sum(deltas) / len(deltas)
    check("+10 martial tilts ~1.3-2.0 raw margin", 1.3 <= mean_d <= 2.0,
          f"{mean_d:.2f}")

    # --- (ii) the armed deferral: deferred-unengaged == inline, byte-equal
    from db import war_field as wf

    def _v_fixture():
        world_restore(conn, snap)
        we._configured["done"] = False
        d0 = _today(conn)
        _init_cursor(conn, we, d0)
        ctx = we.WarContext(conn, d0)
        pairs = _live_pairs(we, conn, ctx)
        if not pairs:
            return None
        a, b = sorted(pairs)[0]
        war = _craft_war(conn, we, "cb_border_raid", a, b, b, "", d0 + 1)
        end = d0 + 1 + we.MUSTER_DAYS_ATK
        for d in range(d0 + 1, end + 1):
            we.daily_pass(conn, d, [])
        return war, end, wf.next_campaign_day(war["id"], end)

    def _war_det(wid):
        row = _one(conn, "MATCH (w:WarNode {id: $id}) RETURN w.detail",
                   {"id": wid})
        return json.loads(row[0]) if row and row[0] else {}

    def _arm(wid, ds, plant=None):
        det = _war_det(wid)
        det["battle_pending"] = {"day": ds}
        if plant:
            det.update(plant)
        conn.execute("MATCH (w:WarNode {id: $id}) SET w.detail = $d",
                     {"id": wid, "d": json.dumps(det)})

    try:
        fx = _v_fixture()
        if not fx:
            check("deferral fixtures (skipped: no cross-realm pair)", True)
        else:
            war, end, ds = fx
            for d in range(end + 1, ds + 2):
                we.daily_pass(conn, d, [])
            fpA = war_fingerprint(conn)
            repA = (json.loads(dict((r[0], r[6]) for r in fpA["wars"])
                               [war["id"]] or "{}")).get("battle") or {}
            check("the inline week left a battle report",
                  bool(repA) and "raw" in repA)

            war, end, ds = _v_fixture()
            for d in range(end + 1, ds):
                we.daily_pass(conn, d, [])
            _arm(war["id"], ds)
            we.daily_pass(conn, ds, [])
            mid = _war_det(war["id"])
            check("the armed week charged bread and waited",
                  (mid.get("battle_pending") or {}).get("upkeep_done")
                  is True
                  and int(mid.get("last_campaign_day") or 0) < ds)
            we.daily_pass(conn, ds + 1, [])
            fpB = war_fingerprint(conn)
            check("deferred-unengaged == inline, byte-for-byte", fpA == fpB,
                  _fp_diff(fpA, fpB))

            # --- (iii) a planted oration fact tilts the field, exactly
            # and deterministically, through the same sweep
            plant = {"summons": {"side": "attacker",
                                 "title": war["attacker_title"],
                                 "due": ds, "answer": "answer_call",
                                 "answer_day": end},
                     "oration": {"day": ds, "band": "success"}}
            rep3s = []
            for _run in (1, 2):
                war, end, ds = _v_fixture()
                for d in range(end + 1, ds):
                    we.daily_pass(conn, d, [])
                _arm(war["id"], ds, plant=plant)
                we.daily_pass(conn, ds, [])
                we.daily_pass(conn, ds + 1, [])
                rep3s.append(_war_det(war["id"]).get("battle") or {})
            rep3 = rep3s[0]
            check("the oration fact reaches the edge, exactly",
                  abs((rep3.get("edge_a", 0) - repA.get("edge_a", 0))
                      - we.ORATION_PTS["success"]) < 1e-6,
                  f"{repA.get('edge_a')} -> {rep3.get('edge_a')}")
            check("a roused host never fares worse",
                  rep3.get("raw", 0) >= repA.get("raw", 0) - 1e-6)
            check("the influenced field replays byte-equal",
                  json.dumps(rep3s[0], sort_keys=True)
                  == json.dumps(rep3s[1], sort_keys=True))
    finally:
        world_restore(conn, snap)


def section_w(conn, we, snap):
    print("W. the siege ledger (M7)")
    import zlib

    # ---- (i) pure derivation: envelope, monotone garrison, byte-equal
    supply = we.siege_supply_days("Count")
    spans, blobs = [], {}
    for k in range(80):
        wid = f"probe_w_{k}"
        invest = 700000 + k
        garrison = (50, 200, 500, 900)[k % 4]
        fell = None
        for d in range(invest + 1, invest + supply + 1):
            if we.siege_progress_at(wid, invest, d, garrison, 0) \
                    >= we.SIEGE_FALL_PROGRESS:
                fell = d
                break
        span = (fell - invest) if fell else supply
        spans.append(span)
        blobs[(wid, invest, garrison)] = span
    check("hunger caps every siege at the larder",
          all(1 <= s <= supply for s in spans))
    mean_fall = sum(spans) / len(spans) + we.MUSTER_DAYS_ATK \
        + we.MARCH_FALLBACK_DAYS
    check("declaration-to-fall sits in the epic's band [60,180]",
          60 <= mean_fall <= 180, f"mean {mean_fall:.0f}d")
    check("the works replay byte-equal", all(
        ((next((d for d in range(iv + 1, iv + supply + 1)
                if we.siege_progress_at(w, iv, d, g, 0)
                >= we.SIEGE_FALL_PROGRESS), None) or (iv + supply)) - iv)
        == span for (w, iv, g), span in blobs.items()))
    mono = True
    for k in range(20):
        wid = f"probe_w_m{k}"
        if we.siege_progress_at(wid, 700100, 700160, 900, 0) > \
                we.siege_progress_at(wid, 700100, 700160, 50, 0):
            mono = False
    check("a stronger garrison never speeds the works", mono)
    check("recorded setbacks shift the works exactly",
          we.siege_progress_at("probe_w_sb", 700100, 700160, 0, 10)
          == max(0, we.siege_progress_at("probe_w_sb", 700100, 700160,
                                         0, 0) - 10))

    # ---- (ii) the live ledger: invest, quiet-day silence, the fall, the
    # overlay, succession independence, the peace
    def _w_fixture():
        world_restore(conn, snap)
        we._configured["done"] = False
        d0 = _today(conn)
        _init_cursor(conn, we, d0)
        ctx = we.WarContext(conn, d0)
        pairs = _live_pairs(we, conn, ctx)
        if not pairs:
            return None
        # a war touching the PLAYER's realm is Tier A (hosts march on the real
        # map and the AI's host orders may withdraw them): this section drives
        # the Tier-B ledger siege, so neither side may be the player's realm.
        # (He may be a duke under a king: realm_of_character climbs to it.)
        _pid_w = we._player_and_titles(conn)[0]
        _p_realm = ctx.realm_of_character(_pid_w) if _pid_w else None
        pairs = [(x, y) for (x, y) in pairs
                 if _p_realm not in (ctx.realm_top(x), ctx.realm_top(y))] \
            or pairs
        a, b = sorted(pairs)[0]
        foe_top = ctx.realm_top(b)
        goal = next((t for t in sorted(ctx.members(foe_top))
                     if ctx._title.get(t, ("",))[0] == "Count"
                     and we._county_fort(conn, t)), None)
        if not goal:
            return None
        war = _craft_war(conn, we, "cb_border_raid", a, b, goal, "", d0 + 1)
        return war, d0

    def _long_larder(wid):
        # The storm legs test the LADDERS, not the larder: a barn-backed larder
        # (commodities) can be as short as ~46 days on this world, and the works
        # (~1.25/day) only pass the ladder minimum near day 44, so a hunger fall
        # beat the weekly council to it. Give the walls the longest larder.
        det, _sc, _st = _war_det(wid)
        sg_ = det.get("siege") or {}
        if sg_.get("invest_day"):
            sg_["supply"] = max(int(sg_.get("supply") or 0), we.SIEGE_MAX_DAYS)
            sg_["days_left"] = max(int(sg_.get("days_left") or 0), we.SIEGE_MAX_DAYS)
            det["siege"] = sg_
            conn.execute("MATCH (w:WarNode {id: $id}) SET w.detail = $d",
                         {"id": wid, "d": json.dumps(det)})
            # Epic F1 (2026-12-07): _siege_pass drains the real castle barn when seeded,
            # so stock the barn to match the long larder before testing storm ladders.
            from db import econ as _econ_ll
            _est_ll = _econ_ll.load(conn)
            _wrow_ll = _one(conn, "MATCH (w:WarNode {id: $id}) RETURN w.goal_title", {"id": wid})
            _fid_ll = (sg_.get("target_loc") or sg_.get("stage_loc")
                       or (we._county_fort(conn, _wrow_ll[0]) if _wrow_ll and _wrow_ll[0] else "") or "")
            if _est_ll.get("seeded_day") and _fid_ll:
                _b_ll = _est_ll.setdefault("barns", {}).setdefault(_fid_ll, {})
                _b_ll["grain_sack"] = max(float(_b_ll.get("grain_sack", 0.0) or 0.0), 800.0)
                _econ_ll.save(conn, _est_ll)

    saved = (we.SCORE_CAPITULATE, we.WAR_FATIGUE_DAYS,
             we.TIERB_CAS_LOSER, we.TIERB_CAS_WINNER,
             we.SIEGE_ASSAULT_P, we.SIEGE_BREACH_BASE, we.SIEGE_BREACH_CAP,
             we.SIEGE_RELIEF_SETBACK_MULT)

    def _crank_quiet(reliefs=True):
        # A frozen-score, bloodless-fields regime so the siege alone must
        # decide. The storm legs ALSO silence relieving-field setbacks —
        # under a frozen score the defender's wins can pile works-undone
        # forever (a regime no real war reaches: those same wins would
        # have ended it at the score gate).
        we.SCORE_CAPITULATE = 999
        we.WAR_FATIGUE_DAYS = 99999
        we.TIERB_CAS_LOSER = (0.0, 0.0, 0.0)
        we.TIERB_CAS_WINNER = (0.0, 0.0, 0.0)
        if not reliefs:
            we.SIEGE_RELIEF_SETBACK_MULT = 0

    def _uncrank():
        (we.SCORE_CAPITULATE, we.WAR_FATIGUE_DAYS, we.TIERB_CAS_LOSER,
         we.TIERB_CAS_WINNER, we.SIEGE_ASSAULT_P, we.SIEGE_BREACH_BASE,
         we.SIEGE_BREACH_CAP, we.SIEGE_RELIEF_SETBACK_MULT) = saved

    def _war_det(wid):
        row = _one(conn, "MATCH (w:WarNode {id: $id}) RETURN w.detail, "
                         "w.score, w.status", {"id": wid})
        return ((json.loads(row[0]) if row and row[0] else {}),
                int(row[1]) if row else 0, row[2] if row else "")

    try:
        fx = _w_fixture()
        if not fx:
            check("siege fixtures (skipped: no cross-realm county pair)",
                  True)
            return
        war, d0 = fx
        _crank_quiet()
        we.SIEGE_ASSAULT_P = 0.0   # leg one: works and hunger only
        invest_expect = d0 + 1 + we.MUSTER_DAYS_ATK + we.MARCH_FALLBACK_DAYS
        for d in range(d0 + 1, invest_expect + 1):
            we.daily_pass(conn, d, [])
        det, _sc, _st = _war_det(war["id"])
        sg = det.get("siege") or {}
        hosts = we._hosts_of(conn, war["id"])
        ha = hosts.get("attacker") or {}
        check("the host sits down on the ledger day",
              int(sg.get("invest_day") or 0) == invest_expect
              and ha.get("state") == "besieging",
              f"{sg.get('invest_day')} vs {invest_expect}, "
              f"{ha.get('state')}")
        check("the garrison is the residue, floored",
              int(sg.get("garrison") or 0) >= we.GARRISON_MIN)
        check("the investment made news", bool(_one(
            conn, "MATCH (e:EventNode {id: $id}) RETURN e.id",
            {"id": f"war_ev_{war['id']}_war_siege_{invest_expect}"})))

        # a quiet siege day replayed writes nothing (Epic F1, 2026-12-07: live daily drain
        # writes once when due > 0 on the first pass of a day, and replaying the same quiet
        # day with due == 0 derives and writes nothing)
        quiet = next(d for d in range(invest_expect + 1, invest_expect + 9)
                     if d % 7 != zlib.crc32(war["id"].encode()) % 7
                     and not we._assault_day(war["id"], d))
        wrow = next(w for w in we.active_wars(conn) if w["id"] == war["id"])
        we._siege_pass(conn, wrow, quiet, [])
        cc = _CountingConn(conn)
        wrow = next(w for w in we.active_wars(conn) if w["id"] == war["id"])
        we._siege_pass(cc, wrow, quiet, [])
        check("a quiet siege day writes nothing", cc.writes == 0,
              f"{cc.writes} writes")

        # ride to the fall (Epic F1, 2026-12-07: causal hunger collapse drains def_morale
        # -4/day after days_left hits 0 until def_morale <= 25 rather than instant-falling
        # at invest + supply or prog >= 100)
        fall_day = None
        _max_sup = int(sg.get("supply") or 0)
        for d in range(invest_expect + 1, invest_expect + _max_sup + 30):
            we.daily_pass(conn, d, [])
            det, _sc, _st = _war_det(war["id"])
            if (det.get("siege") or {}).get("fallen_day"):
                fall_day = d
                break
        check("the gates open within the larder", fall_day is not None
              and fall_day <= invest_expect + _max_sup + 25,
              f"fall_day={fall_day} invest={invest_expect} supply={_max_sup}")
        occ = _one(conn, "MATCH (g:TitleNode {id: $g})-[o:OCCUPIED_BY]->"
                         "(t:TitleNode {id: $t}) RETURN o.war_id",
                   {"g": war["goal_title"], "t": war["attacker_title"]})
        check("the fall lays the overlay, war-stamped",
              occ is not None and occ[0] == war["id"])
        check("the fall made news", bool(_one(
            conn, "MATCH (e:EventNode {id: $id}) RETURN e.id",
            {"id": f"war_ev_{war['id']}_war_fall_{fall_day}"})) if fall_day
            else False)
        hosts = we._hosts_of(conn, war["id"])
        check("the host stands down to hold what it won",
              (hosts.get("attacker") or {}).get("state") == "camped")

        # the green gate: kill the occupied holder — the heir inherits,
        # the occupation persists (the overlay is invisible to succession)
        holder = _one(conn, "MATCH (c:Character)-[:HOLDS_TITLE]->"
                            "(t:TitleNode {id: $t}) WHERE "
                            "coalesce(c.is_dead, false) = false "
                            "RETURN c.id LIMIT 1", {"t": war["goal_title"]})
        if holder:
            from db import death_engine as de_
            de_.kill(conn, holder[0], "illness",
                     at_minute=(fall_day + 1) * 1440 + 600)
            new_holder = _one(conn, "MATCH (c:Character)-[:HOLDS_TITLE]->"
                                    "(t:TitleNode {id: $t}) WHERE "
                                    "coalesce(c.is_dead, false) = false "
                                    "RETURN c.id LIMIT 1",
                              {"t": war["goal_title"]})
            occ2 = _one(conn, "MATCH (g:TitleNode {id: $g})-[o:OCCUPIED_BY]"
                              "->(:TitleNode) RETURN o.war_id",
                        {"g": war["goal_title"]})
            check("the occupied holder dies; someone inherits",
                  new_holder is not None
                  and new_holder[0] != holder[0])
            check("the occupation survives the succession",
                  occ2 is not None and occ2[0] == war["id"])
        else:
            check("occupied-holder succession (skipped: no holder)", True)

        # the peace lifts every overlay of this war
        wrow = next((w for w in we.active_wars(conn)
                     if w["id"] == war["id"]), None)
        if wrow:
            we._make_peace(conn, wrow, "white", (fall_day or quiet) + 2, [])
        check("the peace lifts the occupation", not _one(
            conn, "MATCH (:TitleNode)-[o:OCCUPIED_BY]->(:TitleNode) "
                  "WHERE o.war_id = $w RETURN o LIMIT 1",
            {"w": war["id"]}))

        # ---- (iii) the storm: a made breach ends it at the walls' price
        _uncrank()
        fx = _w_fixture()
        war, d0 = fx
        _crank_quiet(reliefs=False)
        we.SIEGE_ASSAULT_P = 1.0
        we.SIEGE_BREACH_BASE = 1.0
        we.SIEGE_BREACH_CAP = 1.0
        invest_expect = d0 + 1 + we.MUSTER_DAYS_ATK + we.MARCH_FALLBACK_DAYS
        for d in range(d0 + 1, invest_expect + 1):
            we.daily_pass(conn, d, [])
        _long_larder(war["id"])
        pre = int((we._hosts_of(conn, war["id"]).get("attacker")
                   or {}).get("banners") or 0)
        storm_day = None
        for d in range(invest_expect + 1, invest_expect + 120):
            we.daily_pass(conn, d, [])
            det, _sc, _st = _war_det(war["id"])
            sgx = det.get("siege") or {}
            if sgx.get("fallen_day"):
                storm_day = d
                break
        det, _sc, _st = _war_det(war["id"])
        sgx = det.get("siege") or {}
        post = int((we._hosts_of(conn, war["id"]).get("attacker")
                    or {}).get("banners") or 0)
        check("a certain breach ends the siege by storm",
              storm_day is not None and sgx.get("how") == "storm",
              f"storm_day={storm_day} status={_sc},{_st} siege={sgx} "
              f"hosts={[(k, h['state'], h['banners'], h.get('loc_id')) for k, h in we._hosts_of(conn, war['id']).items()]} "
              f"tier={war.get('tier')} start={invest_expect}")
        check("the walls take their price on the way over",
              post < pre, f"{pre} -> {post}")

        # ---- (iv) a thrown-back storm teaches the works
        _uncrank()
        fx = _w_fixture()
        war, d0 = fx
        _crank_quiet(reliefs=False)
        we.SIEGE_ASSAULT_P = 1.0
        we.SIEGE_BREACH_BASE = -1.0   # every ladder comes down again
        we.SIEGE_BREACH_CAP = 0.0
        invest_expect = d0 + 1 + we.MUSTER_DAYS_ATK + we.MARCH_FALLBACK_DAYS
        for d in range(d0 + 1, invest_expect + 1):
            we.daily_pass(conn, d, [])
        _long_larder(war["id"])
        # NB: relieving-field setbacks (positive) land on OTHER days and
        # keep the net above zero — the teach is asserted as the exact
        # across-the-assault-day delta, never as a net sign.
        taught, teach_ok = None, False
        for d in range(invest_expect + 1, invest_expect + 120):
            det0, _s0, _t0 = _war_det(war["id"])
            sb0 = int((det0.get("siege") or {}).get("setback") or 0)
            we.daily_pass(conn, d, [])
            det, _sc, _st = _war_det(war["id"])
            sgx = det.get("siege") or {}
            if int(sgx.get("last_assault_day") or 0) == d \
                    and not sgx.get("fallen_day"):
                taught = d
                teach_ok = int(sgx.get("setback") or 0) \
                    == sb0 - we.SIEGE_ASSAULT_TEACH
                break
            if sgx.get("fallen_day"):
                break
        check("a thrown-back storm still teaches the works",
              taught is not None and teach_ok and bool(_one(
                  conn, "MATCH (e:EventNode {id: $id}) RETURN e.id",
                  {"id": f"war_ev_{war['id']}_war_assault_{taught}"})))

        # ---- (v) determinism: the whole arc, twice, byte-for-byte
        _uncrank()
        fps = []
        for _run in (1, 2):
            fx = _w_fixture()
            war, d0 = fx
            _crank_quiet()
            for d in range(d0 + 1, d0 + 70):
                we.daily_pass(conn, d, [])
            fps.append(war_fingerprint(conn))
            _uncrank()
        check("the siege arc replays byte-for-byte", fps[0] == fps[1],
              _fp_diff(fps[0], fps[1]))
    finally:
        _uncrank()
        world_restore(conn, snap)


def section_x(conn, we, snap):
    print("X. the leaguer (M8) — the player's own walls")
    import zlib
    from db import war_leaguer as wl

    # ---- (0) the no-death sweep: the escalade has no grave to fall in
    bands = set()
    for k in range(400):
        b, _t = wl.escalade_band(f"probe_x_{k % 7}", 700000 + k,
                                 "probe_pid", ("walls", "gatehouse",
                                               "keep")[k % 3], k % 2 == 0)
        bands.add(b)
    check("a falling castle never kills (no death band, 400 keys)",
          bands <= {"unscathed", "minor", "grave"}, str(bands))
    # `from db import`, NOT `__import__("drama_engine")`. A bare name loads a
    # SECOND copy of the module — backend/db is sys.path[0] for any probe run as
    # a script — and probe_harness.assert_single_identity, which this file calls
    # at the end of main(), then fails the whole run on "module duality is
    # BACK". That assert was right: two module objects mean two sets of caches
    # and knobs. This probe was the dual-import shim it was watching for.
    from db import drama_engine as _de_mod
    check("the beat templates stand registered", all(
        k in _de_mod.TEMPLATES
        for k in ("wall_watch", "the_ration_table", "wounded_in_the_hall")))

    def _x_fixture():
        """A war whose GOAL is the player's own county."""
        world_restore(conn, snap)
        we._configured["done"] = False
        d0 = _today(conn)
        _init_cursor(conn, we, d0)
        ctx = we.WarContext(conn, d0)
        prow = _one(conn, "MATCH (p:Character) WHERE 'Player' IN p.roles "
                          "RETURN p.id LIMIT 1")
        if not prow:
            return None
        pid = prow[0]
        ptitles = sorted(r[0] for r in _rows(
            conn, "MATCH (c:Character {id: $c})-[:HOLDS_TITLE]->"
                  "(t:TitleNode) RETURN t.id", {"c": pid}))
        goal = next((t for t in ptitles
                     if ctx._title.get(t, ("",))[0] == "Count"
                     and we._county_fort(conn, t)), None)
        if not goal:
            return None
        p_top = ctx.realm_of_character(pid)
        # the STRONGEST foe: a weak one is beaten on the ledger and the AI's
        # host orders (W3-B3) withdraw him before he ever sits down, so the
        # siege this section needs would never invest
        foe = max((e for e in we._evaluators(conn)
                   if not e.startswith("probe_")
                   and ctx.realm_top(e) != p_top
                   and ctx.strength(e) > 0),
                  key=lambda e: (ctx.strength(e), e), default=None)
        if not foe or not p_top:
            return None
        war = _craft_war(conn, we, "cb_border_raid", foe, p_top, goal,
                         "", d0 + 1)
        return {"war": war, "d0": d0, "pid": pid, "goal": goal,
                "fort": we._county_fort(conn, goal),
                "invest": d0 + 1 + we.MUSTER_DAYS_ATK
                + we.MARCH_FALLBACK_DAYS}

    # The module-duality lesson (M6, section S): the scene path runs on
    # war_leaguer's OWN binding of war_engine (db.war_engine), a separate
    # instance from this probe's flat import — every crank must hit BOTH,
    # or the inline ledger and the scene fight under different knobs.
    _KNOBS = ("SCORE_CAPITULATE", "WAR_FATIGUE_DAYS", "TIERB_CAS_LOSER",
              "TIERB_CAS_WINNER", "SIEGE_ASSAULT_P", "SIEGE_BREACH_BASE",
              "SIEGE_BREACH_CAP", "SIEGE_RELIEF_SETBACK_MULT")
    _mods = [we] + ([wl.we] if wl.we is not we else [])
    saved = ([tuple(getattr(m, k) for k in _KNOBS) for m in _mods],
             wl.LEAGUER_SORTIE_P)

    def _kset(name, value):
        for m in _mods:
            setattr(m, name, value)

    def _crank(reliefs=False):
        _kset("SCORE_CAPITULATE", 999)
        _kset("WAR_FATIGUE_DAYS", 99999)
        _kset("TIERB_CAS_LOSER", (0.0, 0.0, 0.0))
        _kset("TIERB_CAS_WINNER", (0.0, 0.0, 0.0))
        if not reliefs:
            _kset("SIEGE_RELIEF_SETBACK_MULT", 0)

    def _uncrank():
        for m, vals in zip(_mods, saved[0]):
            for k, v in zip(_KNOBS, vals):
                setattr(m, k, v)
        wl.LEAGUER_SORTIE_P = saved[1]

    def _wdet(wid):
        row = _one(conn, "MATCH (w:WarNode {id: $id}) RETURN w.detail, "
                         "w.status, w.outcome", {"id": wid})
        return ((json.loads(row[0]) if row and row[0] else {}),
                row[1] if row else "", row[2] if row else "")

    try:
        fx = _x_fixture()
        if not fx:
            check("leaguer fixtures (skipped: no player county/foe)", True)
            return
        war, d0, pid = fx["war"], fx["d0"], fx["pid"]
        _crank()

        # ---- (i) the preparations are recorded facts with exact effects
        conn.execute("MATCH (t:TitleNode {id: $t}) SET t.gold = 5000",
                     {"t": fx["goal"]})
        prep_day = d0 + 3
        for d in range(d0 + 1, prep_day + 1):
            we.daily_pass(conn, d, [])
        _set_today(conn, prep_day)
        r1 = wl.act(conn, "prep_provisions")
        r2 = wl.act(conn, "prep_levy_in")
        r3 = wl.act(conn, "prep_relief")
        det, _st, _oc = _wdet(war["id"])
        prep = det.get("leaguer_prep") or {}
        grow = _one(conn, "MATCH (t:TitleNode {id: $t}) "
                          "RETURN coalesce(t.gold, 0)", {"t": fx["goal"]})
        # commodities waves 2-5: on a seeded econ the provisions are grain
        # bought from the capital's store at its price (war_engine.
        # _apply_prep_provisions), not the flat PROVISIONS_COST - the chest pays
        # what the sacks cost; an unseeded world keeps the flat price
        from db import econ as _econ_p
        _seeded = bool(_econ_p.load(conn).get("seeded_day"))
        # Epic F1 / v2.19 B (2026-12-07): county stock belongs to its folk, so
        # war_engine.provisions_pay pays ('folk', cap_cid) from the chest even when
        # buying grain from the lord's own county store (never a 0d free take).
        check("provisions bought and paid from the chest",
              r1.get("ok") is True and prep.get("provisions")
              and (0 < 5000 - int(grow[0]) if _seeded
                   else int(grow[0]) == 5000 - we.PROVISIONS_COST),
              f"seeded={_seeded} gold 5000 -> {int(grow[0])}")
        check("the levy called inside, the rider gone out",
              r2.get("ok") is True and r3.get("ok") is True
              and prep.get("levy_in")
              and (prep.get("relief") or {}).get("day") == prep_day)
        check("a second lay-in is deflected",
              wl.act(conn, "prep_provisions").get("ok") is False)
        rider_taken = bool((prep.get("relief") or {}).get("taken"))
        check("the rider's fate is the keyed roll",
              rider_taken == (we.h01(f"relief_rider|{war['id']}|{prep_day}")
                              < we.RELIEF_RIDER_TAKEN_P))

        # residue before the ring closes, for the garrison arithmetic
        res_row = _one(conn, "MATCH (t:TitleNode {id: $t}) RETURN "
                             "coalesce(t.military_strength, 0)",
                       {"t": fx["goal"]})
        residue_pre = int(res_row[0]) if res_row else 0

        # ---- (ii) investment on the witnessed clock
        for d in range(prep_day + 1, fx["invest"] + 1):
            we.daily_pass(conn, d, [])
        det, _st, _oc = _wdet(war["id"])
        sg = det.get("siege") or {}
        from db import finance_engine as _fe, finance_military as _fm
        # Knights P3 (logs/knights_plan/knights.md:121) + P4 (knights.md:139):
        # hall knights (+25 each via finance_military.garrison_bonus) and the
        # Captain of the Guard on the walls (+0/+25/+50 in sg['captain_banners'])
        # add to the seat's base garrison before LEVY_IN_GARRISON_MULT.
        base_g = (max(we.GARRISON_MIN, int(residue_pre * we.GARRISON_SHARE))
                  + _fm.garrison_bonus(_fe._load_state(conn), fx["goal"], conn=conn)
                  + int(sg.get("captain_banners") or 0))
        # P11a/P11b (49f58dfd / 9b74b33a): an outer_gate approach on a joined
        # castle keeps the player clock but halves its pace (OUTER_GATE_PACE_MULT).
        _exp_pace = (we.SIEGE_PLAYER_PACE * we.OUTER_GATE_PACE_MULT
                     if sg.get("approach") == "outer_gate"
                     else we.SIEGE_PLAYER_PACE)
        check("the ring closes on the player clock",
              sg.get("player") is True
              and int(sg.get("invest_day") or 0) == fx["invest"]
              and float(sg.get("pace") or 0) == _exp_pace,
              f"player={sg.get('player')} invest={sg.get('invest_day')}/{fx['invest']} "
              f"pace={sg.get('pace')}/{_exp_pace} approach={sg.get('approach')}")
        from db import econ as _econ
        _est = _econ.load(conn)
        _has_barn = bool(_est.get("seeded_day") and fx["fort"] in (_est.get("barns") or {}))
        # Epic F1 (2026-12-07): castle barn larder divides by garrison * 1.0 + civ_mouths * 0.5
        # plus finance_military.supply_bonus (war_engine._siege_pass).
        _c_burn = max(1, int(round(int(sg.get("garrison") or 1) * 1.0
                                   + int(sg.get("civ_mouths") or 0) * 0.5)))
        _exp_sup = (
            max(we.SIEGE_MIN_DAYS, min(we.SIEGE_MAX_DAYS,
                _econ.barn_food_pd(_est, fx["fort"]) // _c_burn))
            + _fm.supply_bonus(_fe._load_state(conn), fx["goal"])
            if _has_barn else (we.SIEGE_PLAYER_SUPPLY + we.PROVISIONS_SUPPLY_DAYS
                               + _fm.supply_bonus(_fe._load_state(conn), fx["goal"]))
        )
        check("provisions lengthen the larder exactly",
              int(sg.get("supply") or 0) == _exp_sup,
              f"got={sg.get('supply')} exp={_exp_sup} burn={_c_burn}")
        check("the levy inside thickens the garrison exactly",
              int(sg.get("garrison") or 0)
              == int(base_g * we.LEVY_IN_GARRISON_MULT))

        # ---- (iii) the barred gates: travel and post, place and person
        _teleport_player(conn, pid, fx["fort"])
        _set_today(conn, fx["invest"])
        check("the gates bar the lord inside", wl.travel_refused(conn))
        check("the post stops at the walls (a place property)",
              wl.place_locked(conn, fx["fort"]))
        _teleport_player(conn, pid, None)
        check("an absent lord is not barred (but his walls still are)",
              not wl.travel_refused(conn)
              and wl.place_locked(conn, fx["fort"]))
        _teleport_player(conn, pid, fx["fort"])

        # a relief plea that got through leans on every defending field
        if not rider_taken:
            hosts = we._hosts_of(conn, war["id"])
            war_now = next(w for w in we.active_wars(conn)
                           if w["id"] == war["id"])
            rep = we.resolve_battle(conn, war_now, hosts["attacker"],
                                    hosts["defender"], fx["invest"] + 1)
            det2 = dict(det)
            det2.pop("leaguer_prep", None)
            conn.execute("MATCH (w:WarNode {id: $id}) SET w.detail = $d",
                         {"id": war["id"], "d": json.dumps(det2)})
            war_bare = next(w for w in we.active_wars(conn)
                            if w["id"] == war["id"])
            rep0 = we.resolve_battle(conn, war_bare, hosts["attacker"],
                                     hosts["defender"], fx["invest"] + 1)
            conn.execute("MATCH (w:WarNode {id: $id}) SET w.detail = $d",
                         {"id": war["id"], "d": json.dumps(det)})
            check("the relief that got through is exactly one edge point",
                  abs((rep.get("edge_d", 0) - rep0.get("edge_d", 0))
                      - we.RELIEF_EDGE) < 1e-6)
        else:
            check("relief edge (skipped: the rider was taken)", True)

        # ---- (iv) the walls card: sortie, feast, defiance — exact facts
        day1 = fx["invest"] + 1
        for d in range(fx["invest"] + 1, day1 + 1):
            we.daily_pass(conn, d, [])
        _set_today(conn, day1)
        wl.LEAGUER_SORTIE_P = 2.0   # tonight the postern is charmed
        det, _st, _oc = _wdet(war["id"])
        sb0 = int((det.get("siege") or {}).get("setback") or 0)
        r = wl.act(conn, "sortie")
        det, _st, _oc = _wdet(war["id"])
        sgx = det.get("siege") or {}
        check("a made sortie undoes the works exactly",
              r.get("ok") is True
              and int(sgx.get("setback") or 0)
              == sb0 + wl.LEAGUER_SORTIE_BITE
              and int(sgx.get("last_player_sortie") or 0) == day1)
        check("the men must sleep before the next",
              wl.act(conn, "sortie").get("ok") is False)
        # Epic F1/S1b (2026-12-07): defiant_feast draws real cellar drink (>=0.5 cask) and
        # barn food (dry-cellar refusal is covered in war_want_probe 5g); stock the cellar here.
        if _has_barn:
            _est_f = _econ.load(conn)
            _bf = _est_f.setdefault("barns", {}).setdefault(fx["fort"], {})
            _bf["ale_cask"] = max(float(_bf.get("ale_cask", 0.0) or 0.0), 2.0)
            _bf["grain_sack"] = max(float(_bf.get("grain_sack", 0.0) or 0.0), 20.0)
            _econ.save(conn, _est_f)
        r = wl.act(conn, "defiant_feast")
        det, _st, _oc = _wdet(war["id"])
        check("one feast, once",
              r.get("ok") is True
              and (det.get("siege") or {}).get("feast_done") is True
              and wl.act(conn, "defiant_feast").get("ok") is False)
        r = wl.act(conn, "defy")
        det, _st, _oc = _wdet(war["id"])
        check("defiance is a recorded fact",
              r.get("ok") is True
              and (det.get("siege") or {}).get("defied") is True)

        # ---- (v) the escalade: arm -> scene resolves with today's keys;
        # held leg first (ladders always come, never over)
        _uncrank()
        fx = _x_fixture()
        war, d0, pid = fx["war"], fx["d0"], fx["pid"]
        _crank()
        _kset("SIEGE_ASSAULT_P", 1.0)
        _kset("SIEGE_BREACH_BASE", -1.0)
        _kset("SIEGE_BREACH_CAP", 0.0)
        for d in range(d0 + 1, fx["invest"] + 1):
            we.daily_pass(conn, d, [])
        _teleport_player(conn, pid, fx["fort"])
        # the first appetite day past the minimum works
        esc_day = None
        for d in range(fx["invest"] + 1, fx["invest"] + 30):
            det, _st, _oc = _wdet(war["id"])
            sgx = det.get("siege") or {}
            if sgx.get("fallen_day"):
                break
            prog = we.siege_progress_at(
                war["id"], int(sgx["invest_day"]), d,
                int(sgx.get("garrison") or 0),
                int(sgx.get("setback") or 0),
                pace=float(sgx.get("pace") or 1.0))
            wrow = next(w for w in we.active_wars(conn)
                        if w["id"] == war["id"])
            if d >= fx["invest"] + int(sgx.get("supply") or 0) \
                    or prog >= we.SIEGE_FALL_PROGRESS:
                break
            if we._assault_wants(wrow, sgx, d, prog):
                _set_today(conn, d)
                armed = wl.arm_escalade(conn, d, [])
                if armed == war["id"]:
                    esc_day = d
                    break
            we.daily_pass(conn, d, [])
        if esc_day is None:
            check("escalade day (skipped: hunger beat the ladders)", True)
        else:
            det, _st, _oc = _wdet(war["id"])
            check("the escalade arms as a written fact",
                  int((det.get("assault_pending") or {}).get("day") or 0)
                  == esc_day)
            we.daily_pass(conn, esc_day, [])
            det, _st, _oc = _wdet(war["id"])
            check("the armed day waits for the scene",
                  int((det.get("siege") or {})
                      .get("last_assault_day") or 0) < esc_day)
            r = wl.act(conn, "man_the_walls")
            check("the walls open the station choice",
                  r.get("ok") is True
                  and r["scene"]["phase"] == "esc_station")
            r = wl.act(conn, "station_gatehouse")
            det, _st, _oc = _wdet(war["id"])
            check("the station is the storm: resolved TODAY, thrown back",
                  r.get("ok") is True
                  and int((det.get("siege") or {})
                          .get("last_assault_day") or 0) == esc_day
                  and not (det.get("siege") or {}).get("fallen_day")
                  and r["scene"]["phase"] == "esc_close")
            r = wl.act(conn, "see_it_out")
            check("the held day closes with the men",
                  r.get("ok") is True and r["scene"].get("done") is True)

        # ---- (vi) the breach: the final stand captures — and captivity
        # ALWAYS ends (the green gate)
        _uncrank()
        fx = _x_fixture()
        war, d0, pid = fx["war"], fx["d0"], fx["pid"]
        _crank()
        _kset("SIEGE_ASSAULT_P", 1.0)
        _kset("SIEGE_BREACH_BASE", 1.0)
        _kset("SIEGE_BREACH_CAP", 1.0)
        for d in range(d0 + 1, fx["invest"] + 1):
            we.daily_pass(conn, d, [])
        _teleport_player(conn, pid, fx["fort"])
        esc_day = None
        for d in range(fx["invest"] + 1, fx["invest"] + 30):
            det, _st, _oc = _wdet(war["id"])
            sgx = det.get("siege") or {}
            if sgx.get("fallen_day"):
                break
            prog = we.siege_progress_at(
                war["id"], int(sgx["invest_day"]), d,
                int(sgx.get("garrison") or 0),
                int(sgx.get("setback") or 0),
                pace=float(sgx.get("pace") or 1.0))
            wrow = next(w for w in we.active_wars(conn)
                        if w["id"] == war["id"])
            if d >= fx["invest"] + int(sgx.get("supply") or 0) \
                    or prog >= we.SIEGE_FALL_PROGRESS:
                break
            if we._assault_wants(wrow, sgx, d, prog):
                _set_today(conn, d)
                if wl.arm_escalade(conn, d, []) == war["id"]:
                    esc_day = d
                    break
            we.daily_pass(conn, d, [])
        if esc_day is None:
            check("breach day (skipped: the works beat the ladders)", True)
        else:
            we.daily_pass(conn, esc_day, [])
            wl.act(conn, "man_the_walls")
            r = wl.act(conn, "station_keep")
            det, _st, _oc = _wdet(war["id"])
            check("the breach carries to the hall doors",
                  r.get("ok") is True and r["scene"]["phase"] == "esc_final"
                  and (det.get("siege") or {}).get("fallen_day") == esc_day
                  and (det.get("siege") or {}).get("how") == "storm")
            occ = _one(conn, "MATCH (g:TitleNode {id: $g})-[o:OCCUPIED_BY]"
                             "->(:TitleNode) RETURN o.war_id",
                       {"g": fx["goal"]})
            check("the fall lays the overlay on HIS county",
                  occ is not None and occ[0] == war["id"])
            r = wl.act(conn, "lay_down_sword")
            edge = _one(conn, "MATCH (c:Character {id: $c})-[p:PRISONER_OF]"
                              "->(:TitleNode) RETURN p.war_id", {"c": pid})
            capt = we._load_state(conn).get("captivity") or {}
            check("the falling castle captures, never kills",
                  r.get("ok") is True and edge is not None
                  and capt.get("war_id") == war["id"])
            # captivity ALWAYS ends — ride the daily passes to the day
            until = int(capt.get("until_day") or 0)
            for d in range(esc_day + 1, until + 2):
                we.daily_pass(conn, d, [])
            edge2 = _one(conn, "MATCH (c:Character {id: $c})-[p:PRISONER_OF]"
                               "->(:TitleNode) RETURN p LIMIT 1",
                         {"c": pid})
            check("captivity always ends (the green gate)",
                  edge2 is None
                  and "captivity" not in we._load_state(conn))

        # ---- (vii) the keys given: two-step confirm, no capture, gates unbar
        _uncrank()
        fx = _x_fixture()
        war, d0, pid = fx["war"], fx["d0"], fx["pid"]
        _crank()
        for d in range(d0 + 1, fx["invest"] + 2):
            we.daily_pass(conn, d, [])
        _teleport_player(conn, pid, fx["fort"])
        _set_today(conn, fx["invest"] + 1)
        _pt_set = set(we._player_and_titles(conn)[1] or ())
        is_def_leader = war["defender_title"] in _pt_set
        r_ask = wl.act(conn, "yield_the_keys")
        det0, st0, _oc0 = _wdet(war["id"])
        chips0 = [c.get("id") for c in (r_ask.get("scene") or {}).get("chips") or []]
        check("asking terms / giving keys opens a written confirm card without surrendering",
              r_ask.get("ok") is True
              and (r_ask.get("scene") or {}).get("phase") == "parley_terms"
              and "confirm_yield" in chips0
              and st0 == "raging"
              and not (det0.get("siege") or {}).get("fallen_day"),
              f"phase={(r_ask.get('scene') or {}).get('phase')} st={st0}")
        was_town = (det0.get("siege") or {}).get("stage") == "town"
        r = wl.act(conn, "confirm_yield")
        det, stw, oc = _wdet(war["id"])
        if not is_def_leader and was_town and stw == "raging" \
                and not (det.get("siege") or {}).get("fallen_day") \
                and (det.get("siege") or {}).get("stage") == "castle":
            # Joined castle: first confirm yields the town wall; second yields the castle.
            r = wl.act(conn, "confirm_yield")
            det, stw, oc = _wdet(war["id"])
        edge = _one(conn, "MATCH (c:Character {id: $c})-[p:PRISONER_OF]->"
                          "(:TitleNode) RETURN p LIMIT 1", {"c": pid})
        if is_def_leader:
            check("the keys end the war on the attacker's terms",
                  r.get("ok") is True and stw == "ended" and oc == "attacker",
                  f"ok={r.get('ok')} st={stw} oc={oc}")
        else:
            occ = _one(conn, "MATCH (g:TitleNode {id: $g})-[o:OCCUPIED_BY]->"
                             "(:TitleNode) WHERE o.war_id = $w RETURN o.war_id",
                       {"g": fx["goal"], "w": war["id"]})
            check("a vassal's keys yield only his castle, leaving his liege's war raging",
                  r.get("ok") is True and stw == "raging"
                  and bool((det.get("siege") or {}).get("fallen_day"))
                  and (det.get("siege") or {}).get("how") == "yield"
                  and occ is not None,
                  f"ok={r.get('ok')} st={stw} sg={det.get('siege')} occ={occ}")
        check("a yielded lord is not a taken one", edge is None)
        check("the gates unbar after the keys are given", not wl.travel_refused(conn))

        # ---- (viii) determinism: the whole leaguer arc, twice
        fps = []
        for _run in (1, 2):
            fx = _x_fixture()
            war, d0 = fx["war"], fx["d0"]
            _crank()
            for d in range(d0 + 1, d0 + 45):
                we.daily_pass(conn, d, [])
            fps.append(war_fingerprint(conn))
            _uncrank()
        check("the leaguer arc replays byte-for-byte", fps[0] == fps[1],
              _fp_diff(fps[0], fps[1]))
    finally:
        _uncrank()
        world_restore(conn, snap)


def section_y(conn, we, snap):
    print("Y. crowns & chains (M9) — the player's own statecraft")

    def _mk_independent():
        """The player's county stands alone: HIS banner, HIS wars."""
        world_restore(conn, snap)
        we._configured["done"] = False
        d0 = _today(conn)
        _init_cursor(conn, we, d0)
        prow = _one(conn, "MATCH (p:Character) WHERE 'Player' IN p.roles "
                          "RETURN p.id LIMIT 1")
        if not prow:
            return None
        pid = prow[0]
        ptitles = sorted(r[0] for r in _rows(
            conn, "MATCH (c:Character {id: $c})-[:HOLDS_TITLE]->"
                  "(t:TitleNode) RETURN t.id", {"c": pid}))
        if not ptitles:
            return None
        # his war title (the realm he rules, not the first id - a county sorts before his realm
        # title on worlds where he holds both: the war was 'not his to end', KeyError arrive_day)
        mine = we._player_war_title(conn)[1] or ptitles[0]
        _rows(conn, f"MATCH (t:TitleNode {{id: '{mine}'}})-"
                    "[r:DE_FACTO_VASSAL_OF]->(:TitleNode) DELETE r")
        # A war chest and a mustering yard worthy of a belligerent — a
        # lone county's true strength would (rightly) fail every gate.
        conn.execute("MATCH (t:TitleNode {id: $t}) SET t.gold = 999999, "
                     "t.military_strength = 20000", {"t": mine})
        we._EVAL_CACHE.clear()
        return {"pid": pid, "top": mine, "d0": d0}

    fx = _mk_independent()
    if not fx:
        check("statecraft fixtures (skipped: no player title)", True)
        return
    try:
        # ---- (i) the council: gates spoken, causes lawful
        lc = we.lawful_causes(conn)
        check("an independent banner may make war",
              lc.get("eligible") is True)
        pid, top, d0 = fx["pid"], fx["top"], fx["d0"]
        if not lc.get("causes"):
            check("council causes (skipped: no lawful neighbor)", True)
        else:
            c0 = lc["causes"][0]
            check("the council speaks in sentences",
                  bool(c0.get("line")) and bool(c0.get("counsel"))
                  and not any(ch.isdigit() for ch in
                              c0["line"] + c0["counsel"]))

            # ---- (ii) the declaration runs the REAL machinery
            r = we.player_declare(conn, c0["cb"], c0["def_top"])
            check("the seal goes into the wax", r.get("ok") is True
                  and bool(r.get("war_id")))
            wrow = _one(conn, "MATCH (w:WarNode {id: $id}) RETURN "
                              "w.status, w.attacker_title", {"id":
                              r.get("war_id") or ""})
            check("the war waits on the herald's road",
                  wrow is not None and wrow[0] == "herald"
                  and wrow[1] == top)
            lc2 = we.lawful_causes(conn)
            check("his banner in the field closes the council",
                  lc2.get("eligible") is False)
            r2 = we.player_declare(conn, c0["cb"], c0["def_top"])
            check("a second seal is refused", r2.get("ok") is False)

        # ---- (iii) suing for peace: the keyed ear
        fx = _mk_independent()
        pid, top, d0 = fx["pid"], fx["top"], fx["d0"]
        ctx = we.WarContext(conn, d0)
        foe = next((e for e in we._evaluators(conn)
                    if not e.startswith("probe_")
                    and ctx.realm_top(e) != top
                    and ctx.strength(e) > 0), None)
        if not foe:
            check("sue fixtures (skipped: no foe)", True)
        else:
            foe = ctx.realm_top(foe)
            goal = next((t for t in sorted(ctx.members(foe))
                         if ctx._title.get(t, ("",))[0] == "Count"), foe)
            war = _craft_war(conn, we, "cb_border_raid", top, foe, goal,
                             "", d0 + 1, score=-50)
            from db import peace_terms as pt
            from db import diplomacy as dpl

            def _arrive(wid, res, capitulate_expected=False):
                """Ride the courier to its arrival day (the peace is struck,
                or refused, on ARRIVAL: priced peace). Returns whether
                peace_terms.acceptance - the one judge - would accept."""
                w = next((x for x in we.active_wars(conn) if x["id"] == wid),
                         None)
                if w is None:
                    return None
                arrive = int(res["arrive_day"])
                side = we._player_belligerent(conn, w)
                _es, _etop, eruler = pt._enemy(conn, w, side)
                if capitulate_expected:
                    expect = True
                else:
                    expect = pt.acceptance(conn, w, pt.other(side), eruler,
                                           0, arrive)[0]
                _set_today(conn, arrive)
                dpl.daily_step(conn, arrive)
                return expect

            _set_today(conn, d0 + 2)
            r = we.sue_for_peace(conn, war["id"])
            check("a white-peace offer rides a courier, it does not settle",
                  r.get("ok") is True and r.get("sent") is True
                  and int(r.get("arrive_day") or 0) > d0 + 2
                  and r.get("made_peace") is None)
            wrow = _one(conn, "MATCH (w:WarNode {id: $id}) RETURN "
                              "w.status", {"id": war["id"]})
            check("the war rages while the herald is on the road",
                  wrow[0] == "raging")
            r2 = we.sue_for_peace(conn, war["id"])
            check("their ear stays cold a while",
                  r2.get("ok") is False)
            expect = _arrive(war["id"], r)
            wrow = _one(conn, "MATCH (w:WarNode {id: $id}) RETURN "
                              "w.status, w.outcome", {"id": war["id"]})
            check("a winning crown gives no terms (acceptance judges it)",
                  expect is False and wrow[0] == "raging",
                  f"expect={expect} status={wrow[0]}")
            # an even war: the keyed judge decides on the ARRIVAL day
            war = _craft_war(conn, we, "cb_border_raid", top, foe, goal,
                             "", d0 + 20, score=0)
            _set_today(conn, d0 + 40)
            r3 = we.sue_for_peace(conn, war["id"])
            check("an even war's white-peace offer is sent",
                  r3.get("ok") is True and r3.get("sent") is True
                  and int(r3.get("arrive_day") or 0) > d0 + 40)
            expect = _arrive(war["id"], r3)
            wrow = _one(conn, "MATCH (w:WarNode {id: $id}) RETURN "
                              "w.status, w.outcome", {"id": war["id"]})
            check("an even war takes the white peace iff acceptance says so",
                  (wrow[0] == "ended" and wrow[1] == "white") if expect
                  else wrow[0] == "raging",
                  f"expect={expect} status={wrow[0]} outcome={wrow[1]}")

            # capitulation: the loser's way out, by courier, always taken
            war = _craft_war(conn, we, "cb_border_raid", foe, top,
                             next((t for t in sorted(ctx.members(top))
                                   if ctx._title.get(t, ("",))[0]
                                   == "Count"), top),
                             "", d0 + 60, score=55)
            _set_today(conn, d0 + 65)
            gold_before = int(_one(conn, "MATCH (t:TitleNode {id: $t}) "
                                         "RETURN coalesce(t.gold, 0)",
                                   {"t": top})[0])
            r4 = we.offer_capitulation(conn, war["id"])
            wrow = _one(conn, "MATCH (w:WarNode {id: $id}) RETURN "
                              "w.status, w.outcome", {"id": war["id"]})
            check("the capitulation rides a courier, it does not settle",
                  r4.get("ok") is True and r4.get("sent") is True
                  and int(r4.get("arrive_day") or 0) > d0 + 65
                  and wrow[0] == "raging")
            _arrive(war["id"], r4, capitulate_expected=True)
            wrow = _one(conn, "MATCH (w:WarNode {id: $id}) RETURN "
                              "w.status, w.outcome", {"id": war["id"]})
            gold_after = int(_one(conn, "MATCH (t:TitleNode {id: $t}) "
                                        "RETURN coalesce(t.gold, 0)",
                                  {"t": top})[0])
            check("giving them what they came for ends it on their terms",
                  wrow[0] == "ended" and wrow[1] == "attacker"
                  and gold_after < gold_before,
                  f"{wrow} gold {gold_before}->{gold_after}")

        # ---- (iv) prisoners: residency, the coin, the grace
        fx = _mk_independent()
        pid, top, d0 = fx["pid"], fx["top"], fx["d0"]
        ctx = we.WarContext(conn, d0)
        foe = next((e for e in we._evaluators(conn)
                    if not e.startswith("probe_")
                    and ctx.realm_top(e) != top
                    and ctx.strength(e) > 0), None)
        foe = ctx.realm_top(foe) if foe else None
        foe_ruler = ctx.ruler_of(foe) if foe else None
        if not foe or not foe_ruler:
            check("prisoner fixtures (skipped: no foe court)", True)
        else:
            goal = next((t for t in sorted(ctx.members(foe))
                         if ctx._title.get(t, ("",))[0] == "Count"), foe)
            war = _craft_war(conn, we, "cb_border_raid", top, foe, goal,
                             "", d0 + 1)
            captive = foe_ruler   # a titled foe: his realm answers for him
            we._capture(conn, captive, war, top, d0 + 2)
            seat = we._county_fort(conn, top)
            loc = _one(conn, "MATCH (c:Character {id: $c})-[:LOCATED_IN]->"
                             "(l:LocationNode) RETURN l.id", {"c": captive})
            # The dungeon (2.4, D2): at the lord's MATERIALISED keep he is
            # anchored on the keep structure (his cell on the live map).
            in_keep = loc is not None and bool(_one(
                conn, "MATCH (f:LocationNode {id: $f})-[:CONTAINS]->"
                      "(s:LocationNode {id: $s}) RETURN s.id",
                {"f": seat, "s": loc[0]}))
            check("a captive resides under his captor's roof",
                  loc is not None and (loc[0] == seat or in_keep),
                  f"{loc and loc[0]} vs {seat}")
            rows = we.prisoners_of_player(conn)
            # NB: the ransom PRICE rides the line in £sd — coin display
            # is the finance epic's sanctioned number surface; the war
            # doctrine bars war QUANTITIES (banners, scores), not money.
            check("the panel knows who sits in the tower",
                  any(p["cid"] == captive for p in rows)
                  and all(p.get("line") and p.get("name") for p in rows))
            conn.execute("MATCH (t:TitleNode {id: $t}) SET t.gold = 99999",
                         {"t": foe})
            cap_gold = int(_one(conn, "MATCH (t:TitleNode {id: $t}) "
                                      "RETURN coalesce(t.gold, 0)",
                                {"t": top})[0])
            # The dungeon (2.4, D8): the demand is an INSTRUMENT by courier,
            # answered by his people on its arrival (keyed), not coin now.
            from db import diplomacy as _dpw
            r = we.ransom_demand(conn, captive)
            check("the ransom demand rides as a letter", r.get("sent") is True,
                  str(r))
            _dpw.daily_step(conn, max(int(r.get("arrive_day") or 0),
                                      int(_dpw.load_state(conn)["cursor"]) + 1))
            reply = next((i for i in _dpw.load_state(conn)["instruments"]
                          .values() if i.get("reply_of") == r.get("inst_id")),
                         None)
            outcome = ((reply or {}).get("payload") or {}).get("outcome")
            edge = _one(conn, "MATCH (c:Character {id: $c})-[p:PRISONER_OF]"
                              "->(:TitleNode) RETURN p LIMIT 1",
                        {"c": captive})
            cap_gold2 = int(_one(conn, "MATCH (t:TitleNode {id: $t}) "
                                       "RETURN coalesce(t.gold, 0)",
                                 {"t": top})[0])
            home = we._county_fort(conn, foe)
            loc2 = _one(conn, "MATCH (c:Character {id: $c})-[:LOCATED_IN]->"
                              "(l:LocationNode) RETURN l.id", {"c": captive})
            if outcome == "paid":
                check("the ransom moves counted coin and opens the door",
                      edge is None and cap_gold2 > cap_gold)
                check("the freed man rides for his own seat",
                      loc2 is not None and home and loc2[0] == home)
            else:
                check("his people answered on arrival (refused: still held)",
                      outcome in ("refused", "poor") and edge is not None,
                      f"{outcome}")

            # the grace: a second captive set free without price
            we._capture(conn, captive, war, top, d0 + 3)
            op0 = we._one(conn, "MATCH (a:Character {id: $a})-[o:OPINION_OF]"
                                "->(b:Character {id: $b}) RETURN o.score",
                          {"a": captive, "b": pid})
            r = we.set_free(conn, captive)
            edge = _one(conn, "MATCH (c:Character {id: $c})-[p:PRISONER_OF]"
                              "->(:TitleNode) RETURN p LIMIT 1",
                        {"c": captive})
            op1 = we._one(conn, "MATCH (a:Character {id: $a})-[o:OPINION_OF]"
                                "->(b:Character {id: $b}) RETURN o.score",
                          {"a": captive, "b": pid})
            check("grace opens the door and is remembered",
                  r.get("ok") is True and edge is None
                  and int((op1 or [0])[0] or 0)
                  > int((op0 or [0])[0] or 0) - 1
                  and bool(_one(conn, "MATCH (m:MemoryNode {id: $id}) "
                                      "RETURN m.id",
                                {"id": f"mem_freed_{captive}"})))

        # ---- (v) the captive player buys his own road
        fx = _mk_independent()
        pid, top, d0 = fx["pid"], fx["top"], fx["d0"]
        from db import war_field as wfp
        ctx = we.WarContext(conn, d0)
        foe = next((e for e in we._evaluators(conn)
                    if not e.startswith("probe_")
                    and ctx.realm_top(e) != top
                    and ctx.strength(e) > 0), None)
        if not foe:
            check("own-ransom fixtures (skipped)", True)
        else:
            foe = ctx.realm_top(foe)
            goal = next((t for t in sorted(ctx.members(top))
                         if ctx._title.get(t, ("",))[0] == "Count"), top)
            war = _craft_war(conn, we, "cb_border_raid", foe, top, goal,
                             "", d0 + 1)
            war["detail"] = json.dumps(
                {**json.loads(war["detail"] or "{}"),
                 "summons": {"side": "defender", "title": goal}})
            st = we._load_state(conn)
            _set_today(conn, d0 + 4)
            wfp._captivity_begin(conn, war, d0 + 4, st)
            we._save_state(conn, st)
            conn.execute("MATCH (c:Character {id: $c}) SET c.gold = 99999",
                         {"c": pid})
            r = we.pay_own_ransom(conn)
            edge = _one(conn, "MATCH (c:Character {id: $c})-[p:PRISONER_OF]"
                              "->(:TitleNode) RETURN p LIMIT 1", {"c": pid})
            gold = int(_one(conn, "MATCH (c:Character {id: $c}) RETURN "
                                  "coalesce(c.gold, 0)", {"c": pid})[0])
            check("the coin is counted and the gate opens",
                  r.get("ok") is True and edge is None and gold < 99999
                  and "captivity" not in we._load_state(conn))

        # ---- (vi) the sheriff's gaol stands in the town charter
        try:
            from db import test_tier3_voronoi as _vor
            check("the county gaol is in the town's bones",
                  "County Gaol" in _vor.BUILDING_CATALOG)
        except Exception:
            check("county gaol charter (skipped: no worldgen module)", True)
    finally:
        world_restore(conn, snap)
        we._EVAL_CACHE.clear()


def section_z(conn, we, snap):
    print("Z. holy war & the long peace (M10)")
    from db import religion_mechanics as rm
    from db import religion_engine as re_
    from db import religion as rel_

    world_restore(conn, snap)
    we._configured["done"] = False
    d0 = _today(conn)
    prow = _one(conn, "MATCH (p:Character) WHERE 'Player' IN p.roles "
                      "RETURN p.id LIMIT 1")
    if not prow:
        check("holy fixtures (skipped: no player)", True)
        return
    pid = prow[0]
    try:
        rm.ensure_schema(conn)
        rid, _rn = rel_.religion_of(conn, pid)
    except Exception:
        rid = None
    if not rid:
        check("holy fixtures (skipped: player keeps no faith)", True)
        world_restore(conn, snap)
        return
    try:
        # A live save may carry a REAL raging holy war in its slot (the
        # gate would rightly refuse the call) — the fixture starts clean.
        st0 = re_._load_state(conn)
        for k in ("holy_war", "holy_war_called", "peace_of_god"):
            st0.pop(k, None)
        re_._save_state(conn, st0)
        # ---- (i) the called holy war: gates, cost, the recorded word
        conn.execute("MATCH (c:Character {id: $c}) SET c.piety = 100",
                     {"c": pid})
        conn.execute("MATCH (r:ReligionNode {id: $r}) SET r.fervor = 40",
                     {"r": rid})
        r = rm.petition(conn, pid, "call_holy_war")
        check("warm pulpits refuse the call", r.get("ok") is False)
        conn.execute("MATCH (r:ReligionNode {id: $r}) SET r.fervor = 90",
                     {"r": rid})
        p0 = int(_one(conn, "MATCH (c:Character {id: $c}) RETURN "
                            "coalesce(c.piety, 50)", {"c": pid})[0])
        r = rm.petition(conn, pid, "call_holy_war")
        state = re_._load_state(conn)
        called = state.get("holy_war_called") or {}
        p1 = int(_one(conn, "MATCH (c:Character {id: $c}) RETURN "
                            "coalesce(c.piety, 50)", {"c": pid})[0])
        check("white heat takes the call and the coin of the soul",
              r.get("ok") is True and called.get("faith") == rid
              and p1 == p0 - rm.CALL_HOLY_WAR_COST)
        check("a second call is one call", rm.petition(
            conn, pid, "call_holy_war").get("ok") is False)
        facts_in = we._religion_facts(conn, d0 + 10)
        facts_out = we._religion_facts(conn, d0 + we.HOLY_CALL_DAYS + 20)
        check("the preaching burns for its season and gutters",
              facts_in.get("called_faith") == rid
              and "called_faith" not in facts_out)

        # ---- (ii) the Peace of God stills same-faith swords
        r = rm.petition(conn, pid, "peace_of_god")
        state = re_._load_state(conn)
        pog = state.get("peace_of_god") or {}
        check("the Peace of God is read and recorded",
              r.get("ok") is True and pog.get("faith") == rid
              and int(pog.get("until_day") or 0) >= d0)
        check("one peace at a time", rm.petition(
            conn, pid, "peace_of_god").get("ok") is False)
        check("the ledger hears the peace",
              we._religion_facts(conn, d0 + 5).get("peace_faith") == rid)

        # behavioral: a same-faith bordering pair will NOT declare under
        # the peace, and will once it lapses (declaration dice cranked).
        ctx = we.WarContext(conn, d0)
        pairs = [(a, b) for a, b in _live_pairs(we, conn, ctx)
                 if ctx.border_pair(a, b)]
        if not pairs:
            check("peace suppression (skipped: no bordering pair)", True)
        else:
            a, b = sorted(pairs)[0]
            for t in (a, b):
                _rows(conn, f"MATCH (t:TitleNode {{id: '{t}'}})-"
                            "[r:STATE_RELIGION]->(:ReligionNode) DELETE r")
                conn.execute("MATCH (t:TitleNode {id: $t}), "
                             "(r:ReligionNode {id: $r}) "
                             "CREATE (t)-[:STATE_RELIGION]->(r)",
                             {"t": t, "r": rid})
                conn.execute("MATCH (t:TitleNode {id: $t}) "
                             "SET t.gold = 999999", {"t": t})
            # a must clear the strength gate against b, decisively
            conn.execute("MATCH (t:TitleNode {id: $t}) "
                         "SET t.military_strength = 50000", {"t": a})
            # Isolate the pair: truce off every OTHER neighbor, so the
            # only sword a could draw is the one the peace forbids.
            for ev in we._evaluators(conn):
                if ev in (a, b) or ev.startswith("probe_"):
                    continue
                conn.execute("MATCH (x:TitleNode {id: $a}), "
                             "(y:TitleNode {id: $e}) "
                             "CREATE (x)-[:TRUCE_WITH {until_day: $u, "
                             "war_id: 'probe_z'}]->(y)",
                             {"a": a, "e": ev, "u": d0 + 999})
            # the DUALITY lesson: crank the catalog instance the engine
            # BINDS (we.war_catalog is db.war_catalog), never a flat one
            wc = we.war_catalog
            saved_p = {k: wc.CBS[k]["base_p"] for k in wc.CBS}
            for k in wc.CBS:
                wc.CBS[k]["base_p"] = 1.0
            try:
                ctx2 = we.WarContext(conn, d0 + 1)
                we._evaluate_realm(conn, ctx2, a, d0 + 1, [], wars=[])
                w_under = _one(conn, "MATCH (w:WarNode) WHERE "
                                     "w.attacker_title = $a AND "
                                     "w.defender_title = $b RETURN w.id",
                               {"a": a, "b": b})
                check("no sword of the faith against the faith",
                      w_under is None)
                state = re_._load_state(conn)
                state.pop("peace_of_god", None)
                re_._save_state(conn, state)
                ctx3 = we.WarContext(conn, d0 + 2)
                we._evaluate_realm(conn, ctx3, a, d0 + 2, [], wars=[])
                w_after = _one(conn, "MATCH (w:WarNode) WHERE "
                                     "w.attacker_title = $a AND "
                                     "w.defender_title = $b RETURN w.id",
                               {"a": a, "b": b})
                check("the lapsed peace frees the sword",
                      w_after is not None)
            finally:
                for k, v in saved_p.items():
                    wc.CBS[k]["base_p"] = v

        # ---- (iii) the veteran's tale stands registered and gated
        from db import drama_engine as dr
        check("the veteran's tale is in the fire's repertoire",
              "the_veterans_tale" in dr.TEMPLATES)
        import datetime as _dt
        day = _dt.date.fromordinal(d0 + 5)
        made = we.seed_veterans_tale(conn, "loc_probe_fort", day, [], {})
        check("no ended war, no tale", made == 0)
    finally:
        world_restore(conn, snap)


# ---------------------------------------------------------------------------
# M6 fixtures — the witnessed field. A Tier-A war touching the player's
# realm, summons answered, hosts fielded; the probe stands the player at
# the goal county by graph edge (the same edge travel arrivals write).
# ---------------------------------------------------------------------------

def _wf():
    from db import war_field as wf
    return wf


def _set_today(conn, day_ord):
    conn.execute("MATCH (g:GameState) SET g.current_date = $d",
                 {"d": datetime.date.fromordinal(day_ord)})


def _teleport_player(conn, pid, node_id):
    _rows(conn, "MATCH (p:Character {id: $p})-[r:LOCATED_IN]->"
                "(:LocationNode) DELETE r", {"p": pid})
    if node_id:
        conn.execute("MATCH (p:Character {id: $p}), "
                     "(l:LocationNode {id: $l}) "
                     "CREATE (p)-[:LOCATED_IN]->(l)",
                     {"p": pid, "l": node_id})


def _field_fixture(conn, we, snap):
    """(dict or None) — war + summons answered + musters complete."""
    wf = _wf()
    world_restore(conn, snap)
    we._configured["done"] = False
    d0 = _today(conn)
    _init_cursor(conn, we, d0)
    ctx = we.WarContext(conn, d0)
    prow = _one(conn, "MATCH (p:Character) WHERE 'Player' IN p.roles "
                      "RETURN p.id LIMIT 1")
    if not prow:
        return None
    pid = prow[0]
    p_top = ctx.realm_of_character(pid)
    pairs = _live_pairs(we, conn, ctx)
    fix = next(((x, y) for x, y in pairs
                if p_top == ctx.realm_top(x)), None) \
        or next(((x, y) for x, y in pairs
                 if p_top in (ctx.realm_top(x), ctx.realm_top(y))), None)
    if not fix:
        return None
    a, b = fix
    # Real openings pick COUNTY goals — the field needs a county to stand
    # in, so the fixture does what the opening finder does.
    foe_top = ctx.realm_top(b)
    goal = next((t for t in sorted(ctx.members(foe_top))
                 if ctx._title.get(t, ("",))[0] == "Count"
                 and we._county_fort(conn, t)), None)
    if not goal:
        return None
    war = _craft_war(conn, we, "cb_border_raid", a, b, goal, "", d0 + 1)
    det = json.loads(war["detail"] or "{}")
    summ = det.get("summons") or {}
    if not summ:
        return None
    summ["answer"] = "answer_call"
    summ["answer_day"] = d0 + 1
    det["summons"] = summ
    conn.execute("MATCH (w:WarNode {id: $id}) SET w.detail = $d",
                 {"id": war["id"], "d": json.dumps(det)})
    end = d0 + 1 + we.MUSTER_DAYS_ATK
    for d in range(d0 + 1, end + 1):
        we.daily_pass(conn, d, [])
    hosts = we._hosts_of(conn, war["id"])
    if "attacker" not in hosts or "defender" not in hosts:
        return None
    return {"war": war, "end": end, "pid": pid, "d0": d0,
            "goal_fort": we._county_fort(conn, war["goal_title"]),
            "ds": wf.next_campaign_day(war["id"], end)}


def _armed_flow(conn, we, snap, weeks_skip=0, crank=None):
    """Advance to an armed stagger day with the player standing at the
    front (inline weeks in between resolve normally). Returns the fixture
    dict + armed day, or None."""
    wf = _wf()
    fx = _field_fixture(conn, we, snap)
    if not fx:
        return None
    ds = fx["ds"]
    for _ in range(weeks_skip):
        ds = wf.next_campaign_day(fx["war"]["id"], ds)
    for d in range(fx["end"] + 1, ds):
        we.daily_pass(conn, d, [])
    _teleport_player(conn, fx["pid"], fx["goal_fort"])
    _set_today(conn, ds)
    if crank:
        crank()
    armed = wf.arm_battle(conn, ds, [])
    we.daily_pass(conn, ds, [])
    fx["ds"] = ds
    fx["armed"] = armed == fx["war"]["id"]
    return fx


class _CountingConn:
    """Duck-typed conn proxy — counts non-read statements (write budget)."""

    def __init__(self, conn):
        self._conn = conn
        self.writes = 0

    def execute(self, q, params=None):
        head = (q or "").upper()
        if ("CREATE " in head or "SET " in head or "DELETE " in head
                or "MERGE " in head):
            self.writes += 1
        return self._conn.execute(q, params or {})


# ---------------------------------------------------------------------------
# Q. The front: arithmetic, presence gates, announce, arm (M6)
# ---------------------------------------------------------------------------

def section_q(conn, we, snap):
    print("Q. the front: arithmetic, presence, announce, arm")
    wf = _wf()

    ok = True
    for k in range(10):
        wid = f"probe_q_{k}"
        for today in (700000, 700003):
            nd = wf.next_campaign_day(wid, today)
            brute = next(d for d in range(today + 1, today + 9)
                         if d % we.EVAL_PERIOD_DAYS
                         == __import__("zlib").crc32(wid.encode())
                         % we.EVAL_PERIOD_DAYS)
            if nd != brute or nd <= today:
                ok = False
    check("next_campaign_day matches the brute scan", ok)

    fx = _field_fixture(conn, we, snap)
    if not fx:
        check("field fixtures (skipped: no player-realm pair)", True)
        world_restore(conn, snap)
        return
    war, pid, ds = fx["war"], fx["pid"], fx["ds"]

    # presence truth table
    _teleport_player(conn, pid, None)
    check("nowhere is not the front",
          not wf.player_at_front(conn, war))
    _teleport_player(conn, pid, fx["goal_fort"])
    check("the goal fort is the front", wf.player_at_front(conn, war))

    # arming: wrong day refused, right day armed, twice armed once
    _set_today(conn, ds - 1)
    check("no arm off the stagger day",
          wf.arm_battle(conn, ds - 1, []) is None)
    _set_today(conn, ds)
    fp0 = war_fingerprint(conn)
    a1 = wf.arm_battle(conn, ds, [])
    a2 = wf.arm_battle(conn, ds, [])
    det = json.loads(_one(conn, "MATCH (w:WarNode {id: $id}) "
                                "RETURN w.detail", {"id": war["id"]})[0])
    check("the stagger day arms the field, once",
          a1 == war["id"] and a2 == war["id"]
          and int((det.get("battle_pending") or {}).get("day") or 0) == ds)

    # describe: armed day -> dawn chip; reads write nothing
    fp1 = war_fingerprint(conn)
    d1 = wf.describe(conn)
    f1 = wf.front_state(conn)
    fp2 = war_fingerprint(conn)
    check("armed day describes the dawn",
          d1.get("live") and d1.get("phase") == "dawn"
          and (d1.get("chip") or {}).get("id") == "take_your_place",
          str(d1))
    check("standing at the front suppresses the ride chip",
          f1 is not None and f1.get("at_front") is True)
    check("reads write nothing", fp1 == fp2, _fp_diff(fp1, fp2))

    # the announce window, from home
    fx = _field_fixture(conn, we, snap)
    war, pid, ds = fx["war"], fx["pid"], fx["ds"]
    _teleport_player(conn, pid, None)
    _set_today(conn, max(fx["end"], ds - we._wf_lead() if hasattr(we, "_wf_lead")
                         else ds - 3))
    _set_today(conn, ds - 3)
    fr = wf.front_state(conn)
    if fr:
        check("the announce is hedged prose with a road",
              "meet" in fr["line"] and fr.get("target_id"), str(fr))
    else:
        check("announce (skipped: the peeked week reads quiet)", True)
    world_restore(conn, snap)


# ---------------------------------------------------------------------------
# R. The machine: phases, idempotence, resume, abandonment (M6)
# ---------------------------------------------------------------------------

def _walk_flow(conn, wf, station="station_line", speak=False, mercy=True):
    """Drive the session through a whole field day; returns scene list.
    Mercy is ON by default — these walks test the MACHINE, and a
    day-keyed player death mid-walk would drag the game-over layer into
    a determinism comparison (section S owns the death bands, purely)."""
    if mercy:
        st0 = wf.we._load_state(conn)
        st0["mercy"] = True
        wf.we._save_state(conn, st0)
    scenes = []

    def go(action, words=None):
        r = wf.act(conn, action, words)
        scenes.append(r)
        return r

    go("take_your_place")
    go("add_words" if speak else "keep_silence",
       "Hold, and be remembered." if speak else None)
    r = go(station)
    if (r.get("scene") or {}).get("done"):
        return scenes   # no_stand
    go("onward_1")
    go("onward_2")
    r = go("onward_3")
    if (r.get("scene") or {}).get("done"):
        return scenes   # captured/dead ends the day
    go("walk_the_field")
    go("ride_for_home")
    return scenes


def section_r(conn, we, snap):
    print("R. the field machine")
    wf = _wf()
    fx = _armed_flow(conn, we, snap)
    if not fx or not fx["armed"]:
        check("machine fixture (skipped: could not arm)", True,
              str(fx and fx.get("armed")))
        world_restore(conn, snap)
        return
    war, ds = fx["war"], fx["ds"]
    st0 = we._load_state(conn)
    st0["mercy"] = True   # the machine walk, not the death bands (S owns those)
    we._save_state(conn, st0)

    r1 = wf.act(conn, "take_your_place")
    sess = wf._session(conn)
    det = json.loads(_one(conn, "MATCH (w:WarNode {id: $id}) "
                                "RETURN w.detail", {"id": war["id"]})[0])
    check("taking your place opens the session and records presence",
          r1.get("ok") and sess and sess["phase"] == "oration"
          and int((det.get("present") or {}).get("day") or 0) == ds)
    r1b = wf.act(conn, "take_your_place")
    check("taking it twice is one session",
          r1b.get("ok") and wf._session(conn)["phase"] == "oration")

    r2 = wf.act(conn, "add_words", "Hold, and be remembered.")
    det = json.loads(_one(conn, "MATCH (w:WarNode {id: $id}) "
                                "RETURN w.detail", {"id": war["id"]})[0])
    band = (det.get("oration") or {}).get("band")
    check("spoken words become a recorded band",
          r2.get("ok") and band in ("success", "partial_success",
                                    "partial_failure", "full_failure"),
          str(band))
    check("speaking twice is deflected",
          not wf.act(conn, "add_words", "again").get("ok"))

    r3 = wf.act(conn, "station_line")
    det = json.loads(_one(conn, "MATCH (w:WarNode {id: $id}) "
                                "RETURN w.detail", {"id": war["id"]})[0])
    rep = det.get("battle") or {}
    check("the station is the charge: the ledger resolved TODAY",
          r3.get("ok") and int(det.get("last_campaign_day") or 0) == ds
          and int(rep.get("day") or 0) == ds
          and "battle_pending" not in det)
    sess = wf._session(conn)
    if rep.get("battle"):
        check("the scene walks the committed phases",
              sess["phase"] == "clash1"
              and len(rep.get("phases") or []) == 3)
        wf.act(conn, "onward_1")
        wf.act(conn, "onward_2")
        r6 = wf.act(conn, "onward_3")
        sess = wf._session(conn)
        out = sess.get("outcome") or {}
        check("the day resolves to a personal band",
              out.get("band") in ("unscathed", "minor", "grave",
                                  "captured", "dead"), str(out))
        if not (r6.get("scene") or {}).get("done"):
            wf.act(conn, "walk_the_field")
            fin = wf.act(conn, "ride_for_home")
            check("the day closes clean",
                  fin.get("ok") and wf._session(conn)["done"]
                  and not wf.war_field_holds(conn))
        else:
            check("a hard end closes the day itself",
                  wf._session(conn)["done"])
    else:
        check("a quiet week is the enemy not standing",
              sess["done"] and (sess.get("outcome") or {}).get("band")
          == "no_stand")
    check("acting after the end is deflected",
          not wf.act(conn, "onward_1").get("ok"))

    # determinism: the same day, twice, byte-equal scenes
    runs = []
    for _run in (1, 2):
        fx = _armed_flow(conn, we, snap)
        if not fx or not fx["armed"]:
            break
        runs.append(json.dumps(_walk_flow(conn, _wf()), sort_keys=True))
    check("the whole day replays byte-equal",
          len(runs) == 2 and runs[0] == runs[1])

    # abandonment: the sweep is neutral
    fx = _armed_flow(conn, we, snap)
    if fx and fx["armed"]:
        wf.act(conn, "take_your_place")
        wf.act(conn, "keep_silence")
        liege = we._one(conn, "MATCH (c:Character)-[:HOLDS_TITLE]->"
                              "(t:TitleNode {id: $t}) RETURN c.id LIMIT 1",
                        {"t": fx["war"]["attacker_title"]})
        op0 = _opinion_of(conn, liege[0] if liege else None, fx["pid"])
        _set_today(conn, fx["ds"] + 1)
        wf.arm_battle(conn, fx["ds"] + 1, [])   # the finalize rides the hook
        we.daily_pass(conn, fx["ds"] + 1, [])
        sess = wf._session(conn)
        check("an abandoned day closes itself",
              sess and sess["done"] and not wf.war_field_holds(conn))
        check("skipping the scene is never punished",
              _opinion_of(conn, liege[0] if liege else None, fx["pid"])
              == op0)
        det = json.loads(_one(conn, "MATCH (w:WarNode {id: $id}) "
                                    "RETURN w.detail",
                              {"id": fx["war"]["id"]})[0])
        check("the swept week still fought (a day late, same keys)",
              int(det.get("last_campaign_day") or 0) == fx["ds"])
    world_restore(conn, snap)


# ---------------------------------------------------------------------------
# S. Fates, the save, and the personal roll (M6) — runs adjacent to L
# ---------------------------------------------------------------------------

def section_s(conn, we, snap):
    print("S. the save and the personal roll")
    wf = _wf()

    # --- the personal roll, swept pure (no world writes) ------------------
    bands = {}
    deaths_off_gate = 0
    mercy_deaths = 0
    n = 0
    for k in range(120):
        wid = f"probe_s_w{k % 12}"
        day = 700000 + 7 * k
        for station in ("line", "reserve", "hang_back"):
            for won in (True, False):
                b, total = wf.personal_band(wid, day, "probe_pid", station,
                                            won)
                bands[(station, won, b)] = bands.get(
                    (station, won, b), 0) + 1
                n += 1
                if b == "dead" and not (station == "line" and not won):
                    deaths_off_gate += 1
                if b == "captured" and won:
                    deaths_off_gate += 1
                bm, _tm = wf.personal_band(wid, day, "probe_pid", station,
                                           won, mercy=True)
                if bm == "dead":
                    mercy_deaths += 1
    check("death only in the line, only in defeat", deaths_off_gate == 0)
    check("mercy leaves no deaths at all", mercy_deaths == 0)
    line_lost = sum(v for (s, w, b), v in bands.items()
                    if s == "line" and not w)
    line_dead = bands.get(("line", False, "dead"), 0)
    check("the line in defeat is mortal but not a grave",
          line_lost > 0 and 0 < line_dead / line_lost <= 0.20,
          f"{line_dead}/{line_lost}")
    rear_unscathed = bands.get(("hang_back", False, "unscathed"), 0) \
        + bands.get(("hang_back", True, "unscathed"), 0)
    rear_all = sum(v for (s, _w, _b), v in bands.items()
                   if s == "hang_back")
    line_unscathed = bands.get(("line", False, "unscathed"), 0) \
        + bands.get(("line", True, "unscathed"), 0)
    line_all = sum(v for (s, _w, _b), v in bands.items() if s == "line")
    check("the rear is safer than the line, and safe enough",
          rear_unscathed / rear_all >= 0.5
          and rear_unscathed / rear_all > line_unscathed / line_all,
          f"rear {rear_unscathed}/{rear_all} vs line "
          f"{line_unscathed}/{line_all}")
    same = all(wf.personal_band(f"probe_s_w{k % 12}", 700000 + 7 * k,
                                "probe_pid", "line", False)
               == wf.personal_band(f"probe_s_w{k % 12}", 700000 + 7 * k,
                                   "probe_pid", "line", False)
               for k in range(60))
    check("the personal roll replays byte-equal", same)

    # --- the downed man and the save. The dice's determinism is already
    # proven (the byte-equal replay); these legs test the MECHANICS, so
    # the knobs are cranked to force each parity deterministically and
    # restored after. NB: war_field binds its OWN war_engine instance
    # (the from-db import dance) — the crank must hit THAT one, or the
    # fates roll at stock rates while the probe's copy sits cranked.
    wfe = wf.we
    old = {m: (m.FATE_KNIGHT_DEAD, m.FATE_KNIGHT_CAPTURED,
               m.FATE_LEVY_DEAD, m.FATE_WINNER_DEAD) for m in (we, wfe)}
    old_wf = (wf.FIELD_DOWNED_CHANCE, dict(wf.FIELD_SAVE_P))

    def crank_dead():
        for m in (we, wfe):
            m.FATE_KNIGHT_DEAD, m.FATE_KNIGHT_CAPTURED = 0.8, 0.0
            m.FATE_LEVY_DEAD, m.FATE_WINNER_DEAD = 0.5, 0.4
        wf.FIELD_DOWNED_CHANCE = 0.999999

    def uncrank():
        for m in (we, wfe):
            (m.FATE_KNIGHT_DEAD, m.FATE_KNIGHT_CAPTURED,
             m.FATE_LEVY_DEAD, m.FATE_WINNER_DEAD) = old[m]
        wf.FIELD_DOWNED_CHANCE, save_p = old_wf
        wf.FIELD_SAVE_P.clear()
        wf.FIELD_SAVE_P.update(save_p)

    def armed_with_downed(crank_fn, save_p, want_fate, tries=4):
        for skip in range(tries):
            wf.FIELD_SAVE_P["line"] = save_p
            fx = _armed_flow(conn, we, snap, weeks_skip=skip,
                             crank=crank_fn)
            if not fx or not fx["armed"]:
                continue
            wf.FIELD_SAVE_P["line"] = save_p   # module may be re-read
            wf.act(conn, "take_your_place")
            wf.act(conn, "keep_silence")
            r = wf.act(conn, "station_line")
            sess = wf._session(conn)
            d = (sess or {}).get("downed")
            if not d or sess.get("done"):
                continue   # no battle or no fated fall that week
            if d["fate"] != want_fate:
                continue
            return fx, sess, d, r
        return None, None, None, None

    try:
        fx, sess, d, _r = armed_with_downed(crank_dead, 1.01, "dead")
        if not fx:
            check("save-success fixture (skipped: no fated week)", True)
        else:
            wf.act(conn, "onward_1")
            r_save = wf.act(conn, "stand_over")
            sess = wf._session(conn)
            check("the save is made", r_save.get("ok")
                  and sess.get("downed_result") == "saved")
            from db import death_engine as _de_dth  # never the bare name
            check("the saved man is not in the death queue",
                  all(p.get("cid") != d["cid"] for p in
                      _de_dth._load_blob(conn, "pending_deaths")))
            check("the saved man will remember it",
                  bool(_one(conn, "MATCH (m:MemoryNode {id: $id}) "
                                  "RETURN m.id",
                            {"id": f"mem_field_{fx['war']['id']}"
                                   f"_{d['cid']}"})))
            op = _opinion_of(conn, d["cid"], fx["pid"])
            check("a life owed is regard earned", op >= wf.SAVED_OPINION,
                  str(op))
            r_again = wf.act(conn, "stand_over")
            check("a second save attempt is refused",
                  not r_again.get("ok"))
            wf.act(conn, "onward_3")
            sess = wf._session(conn)
            if not sess.get("done"):
                wf.act(conn, "walk_the_field")
                wf.act(conn, "ride_for_home")
            from db import death_engine as de_mod
            de_mod.process_pending_deaths(conn, blocked=set())
            alive = _one(conn, "MATCH (c:Character {id: $c}) WHERE "
                               + de_mod.alive('c') + " RETURN c.id",
                         {"c": d["cid"]})
            check("the saved man lives through the drain", bool(alive))

        # a made save on a CAPTURED man tears up the prisoner edge —
        # unit-level (captures only befall the LOSING side; hunting a
        # losing week would be luck, and luck is what section V is for)
        fx2 = _field_fixture(conn, we, snap)
        if fx2:
            war2 = fx2["war"]
            cid2 = _one(conn, "MATCH (c:Character) WHERE NOT 'Player' IN "
                              "c.roles AND coalesce(c.is_dead, false) = "
                              "false RETURN c.id ORDER BY c.id LIMIT 1")[0]
            conn.execute("MATCH (c:Character {id: $c}), "
                         "(t:TitleNode {id: $t}) CREATE (c)-[:PRISONER_OF "
                         "{war_id: $w, since_day: $d, ransom: 20}]->(t)",
                         {"c": cid2, "t": war2["defender_title"],
                          "w": war2["id"], "d": fx2["ds"]})
            wf._apply_save(conn, war2,
                           {"cid": cid2, "name": "a sworn man",
                            "kind": "knight", "fate": "captured"},
                           fx2["ds"])
            edge = _one(conn, "MATCH (c:Character {id: $c})-"
                              "[p:PRISONER_OF]->(:TitleNode) RETURN p",
                        {"c": cid2})
            check("dragged free before the ransom books him", not edge)

        fx, sess, d, _r = armed_with_downed(crank_dead, -0.01, "dead")
        if not fx:
            check("save-failure fixture (skipped: no fated week)", True)
        else:
            wf.act(conn, "onward_1")
            wf.act(conn, "stand_over")
            sess = wf._session(conn)
            check("the failed save loses him",
                  sess.get("downed_result") == "lost"
                  and d["cid"] in (sess.get("holds") or []))
            from db import death_engine as de_mod
            pend = de_mod._load_blob(conn, "pending_deaths")
            at = next((p.get("at") for p in pend
                       if p.get("cid") == d["cid"]), None)
            check("the dying man holds on until the next dawn",
                  at == (fx["ds"] + 1) * 1440 + 360, str(at))
            wf.act(conn, "onward_3")
            sess = wf._session(conn)
            if not sess.get("done"):
                r_aft = wf.act(conn, "walk_the_field")
                kneel = any(c.get("id") == "kneel_beside"
                            for c in (r_aft.get("scene") or {})
                            .get("chips", []))
                check("the aftermath offers his last words", kneel)
                wf.act(conn, "kneel_beside")
                wf.act(conn, "ride_for_home")
            de_mod.process_pending_deaths(conn, blocked=set())
            gone = _one(conn, "MATCH (c:Character {id: $c}) WHERE "
                              "coalesce(c.is_dead, false) RETURN "
                              "c.died_minute", {"c": d["cid"]})
            check("he dies of his wounds in the night",
                  bool(gone) and int(gone[0] or 0)
                  == (fx["ds"] + 1) * 1440 + 360,
                  str(gone))
    finally:
        uncrank()
        world_restore(conn, snap)


# ---------------------------------------------------------------------------
# T. Equivalence and the write budget (M6)
# ---------------------------------------------------------------------------

def section_t(conn, we, snap):
    print("T. engagement leaves only its own fingerprints")
    wf = _wf()

    # (i) player-absent worlds never grow M6 facts
    fx = _field_fixture(conn, we, snap)
    if not fx:
        check("equivalence fixtures (skipped: no player-realm pair)", True)
        world_restore(conn, snap)
        return
    for d in range(fx["end"] + 1, fx["ds"] + 8):
        we.daily_pass(conn, d, [])
    dets = [json.loads(r[0] or "{}") for r in _rows(
        conn, "MATCH (w:WarNode) RETURN w.detail")]
    st = we._load_state(conn)
    check("an absent player leaves no field facts",
          all("battle_pending" not in dd and "present" not in dd
              and "oration" not in dd for dd in dets)
          and "field" not in st and "captivity" not in st)

    # (ii) an engaged day == a facts-planted unengaged day, on the ledger
    fx = _armed_flow(conn, we, snap)
    if not fx or not fx["armed"]:
        check("engaged-vs-planted (skipped: could not arm)", True)
        world_restore(conn, snap)
        return
    _walk_flow(conn, wf, station="station_reserve", speak=False)
    from db import death_engine as de_mod
    de_mod.process_pending_deaths(conn, blocked=wf.war_field_holds(conn))
    _set_today(conn, fx["ds"] + 1)
    wf.arm_battle(conn, fx["ds"] + 1, [])
    we.daily_pass(conn, fx["ds"] + 1, [])
    de_mod.process_pending_deaths(conn, blocked=wf.war_field_holds(conn))
    fpE = war_fingerprint(conn)
    # The purse a won field gives the player (B4, 10-28) now comes OUT of the beaten side's
    # chest - coin no planted day can move, so an engaged-only divergence like the captured
    # count. Put exactly the spoils back (read from its keyed ledger line) and demand every
    # other penny match.
    spoil_rows = _rows(conn, "MATCH (l:LedgerNode) WHERE l.id CONTAINS $k RETURN l.title_id, l.net",
                       {"k": f"field_spoils|{fx['war']['id']}|"})
    if spoil_rows:
        back = {}
        for t_id, net in spoil_rows:
            back[t_id] = back.get(t_id, 0) - int(net or 0)
        fpE["gold"] = sorted(tuple([r[0], r[1] + back.get(r[0], 0)] + list(r[2:]))
                             for r in fpE["gold"])

    fx2 = _armed_flow(conn, we, snap)
    war = fx2["war"]
    det = json.loads(_one(conn, "MATCH (w:WarNode {id: $id}) "
                                "RETURN w.detail", {"id": war["id"]})[0])
    det["present"] = {"day": fx2["ds"]}   # the one fact engagement recorded
    conn.execute("MATCH (w:WarNode {id: $id}) SET w.detail = $d",
                 {"id": war["id"], "d": json.dumps(det)})
    _set_today(conn, fx2["ds"] + 1)
    wf.arm_battle(conn, fx2["ds"] + 1, [])
    we.daily_pass(conn, fx2["ds"] + 1, [])
    de_mod.process_pending_deaths(conn, blocked=set())
    fpP = war_fingerprint(conn)

    pid_row = _one(conn, "MATCH (p:Character) WHERE 'Player' IN p.roles "
                         "RETURN p.id LIMIT 1")
    pid = pid_row[0] if pid_row else ""

    def scrub(fp):
        import copy
        f2 = copy.deepcopy(fp)
        ws, rs = f2["blobs"]
        try:
            blob = json.loads(ws or "{}")
            for key in ("field", "field_prep", "captivity", "mercy"):
                blob.pop(key, None)
            f2["blobs"] = (json.dumps(blob, sort_keys=True), rs)
        except Exception:
            pass
        # A captured COUNT is a legal engaged-only divergence (the personal
        # roll exists only when he stood there) — whitelisted by the plan.
        f2["prisoners"] = [r for r in f2["prisoners"] if r[0] != pid]
        return f2

    check("engagement leaves the ledger exactly as its facts would",
          scrub(fpE) == scrub(fpP), _fp_diff(scrub(fpE), scrub(fpP)))

    # (iii) the write budget
    fx = _armed_flow(conn, we, snap)
    if fx and fx["armed"]:
        cc = _CountingConn(conn)
        wf.describe(cc)
        wf.front_state(cc)
        wf.describe(cc)
        check("reading the field writes nothing", cc.writes == 0,
              str(cc.writes))
        cc2 = _CountingConn(conn)
        _walk_flow(cc2, wf, station="station_reserve")
        # An engaged day's writes are dominated by standing the cast on
        # the field and sending them home again (~2 LOCATED_IN writes per
        # soul each way) — player-initiated single-row ops spread across
        # an interactive scene, not a tick burst. The ledger's own share
        # stays ~a dozen; the QUIET-day zero above is the load-bearing
        # assert. Knights II adds ~2 per riding knight of the lord's (K7: his
        # battle record on the soul - c.battles/c.last_battle - and a growth
        # roll; K8: the lord SAW him fight, a skill fact): 80 -> 100.
        # Since 60643bef, three features add ~6-9 writes on an engaged day:
        # The Word W5 (080244bd: war_deeds.record_event DeedNode + 2 INVOLVED_IN
        # + 2 KNOWS_DEED = +5), Coin routing (8f06f821/e1d26706: purse.transfer
        # spoils title debit + keyed LedgerNode = +2), and Epic B wave 2
        # (882d89d1: conditions.add battle wounds = +1-2): 100 -> 115.
        check("a whole engaged day stays under the write budget",
              0 < cc2.writes <= 115, str(cc2.writes))
    world_restore(conn, snap)


# ---------------------------------------------------------------------------
# U. Captivity always ends; the homecoming tells the truth (M6)
# ---------------------------------------------------------------------------

def section_u(conn, we, snap):
    print("U. captivity and the homecoming")
    wf = _wf()
    fx = _field_fixture(conn, we, snap)
    if not fx:
        check("captivity fixtures (skipped: no player-realm pair)", True)
        world_restore(conn, snap)
        return
    war, pid, ds = fx["war"], fx["pid"], fx["ds"]

    st = we._load_state(conn)
    wf._captivity_begin(conn, war, ds, st)
    we._save_state(conn, st)
    edge = _one(conn, "MATCH (c:Character {id: $c})-[p:PRISONER_OF]->"
                      "(t:TitleNode) RETURN t.id, p.ransom, p.since_day",
                {"c": pid})
    cap = (we._load_state(conn).get("captivity") or {})
    check("capture writes the edge and the count's ransom",
          bool(edge) and int(edge[1]) == wf.RANSOM_COUNT
          and int(cap.get("until_day") or 0) == ds
          + wf.CAPTIVITY_RELEASE_DAYS)
    check("a captive plans no journeys", wf.travel_refused(conn))

    # the day count frees him — daily or jumped, same end
    for d in range(fx["end"] + 1, ds + wf.CAPTIVITY_RELEASE_DAYS + 2):
        we.daily_pass(conn, d, [])
    edge2 = _one(conn, "MATCH (c:Character {id: $c})-[p:PRISONER_OF]->"
                       "(:TitleNode) RETURN p", {"c": pid})
    st2 = we._load_state(conn)
    check("the count comes home on the appointed day",
          not edge2 and "captivity" not in st2
          and not wf.travel_refused(conn))
    loc = _one(conn, "MATCH (c:Character {id: $c})-[:LOCATED_IN]->"
                     "(n:LocationNode) RETURN n.id", {"c": pid})
    check("released to his own country", bool(loc))

    # peace frees him early
    fx = _field_fixture(conn, we, snap)
    war, pid, ds = fx["war"], fx["pid"], fx["ds"]
    st = we._load_state(conn)
    wf._captivity_begin(conn, war, ds, st)
    we._save_state(conn, st)
    we._make_peace(conn, war, "white", ds + 5, [])
    we.daily_pass(conn, ds + 6, [])
    edge3 = _one(conn, "MATCH (c:Character {id: $c})-[p:PRISONER_OF]->"
                       "(:TitleNode) RETURN p", {"c": pid})
    check("the peace opens every gaol, his included",
          not edge3
          and "captivity" not in we._load_state(conn))

    world_restore(conn, snap)


def main():
    db_path = world_paths.db_file()
    print(f"war probe against {db_path}")
    # BEFORE the world is opened: the pacing decade's pristine copy.
    pacing_world = pacing_world_copy(db_path) if _will_run_pacing() else None
    db = kuzu.Database(db_path)
    conn = kuzu.Connection(db)

    # the copy may predate this epic — bring the schema layers it leans on
    from db import drama_engine
    drama_engine.ensure_schema(conn)
    from db import death_engine
    death_engine.ensure_schema(conn)
    # Money scale (finances epic M0): production migrates on boot BEFORE any
    # war math sees the world — the probe must match, or pence-scale upkeep
    # meets legacy-scale treasuries and no realm can afford to march.
    from db import finance_engine
    finance_engine.ensure_schema(conn)
    finance_engine.ensure_money_scale(conn)
    from db import war_engine as we
    from db import war_catalog as wc
    we._configured["done"] = False
    we.configure(conn)

    snap = world_snapshot(conn)

    # SOVEREIGN_WAR_PROBE_SECTIONS="ABCD" runs a subset — the full suite
    # outlasts a 10-minute leash, so CI-style runs go in two sittings.
    # It WINS over a shard: a caller who names sections gets those sections.
    # Otherwise SOVEREIGN_PROBE_SHARD="k/n" (set by run_probes for a split
    # probe) runs SHARD_GROUPS[k-1]; with neither, every section runs.
    sections_env = os.environ.get("SOVEREIGN_WAR_PROBE_SECTIONS")
    shard_env = os.environ.get("SOVEREIGN_PROBE_SHARD")
    if sections_env:
        wanted = sections_env.upper()
    elif shard_env:
        shard_err = ""
        try:
            k_s, n_s = shard_env.strip().split("/", 1)
            shard_k, shard_n = int(k_s), int(n_s)
        except ValueError:
            shard_k, shard_n = 0, 0
            shard_err = f"SOVEREIGN_PROBE_SHARD={shard_env!r} is not k/n"
        if not shard_err and shard_n != len(SHARD_GROUPS):
            shard_err = (f"shard table has {len(SHARD_GROUPS)} groups but "
                         f"the runner asked for {shard_n}")
        if not shard_err and not 1 <= shard_k <= shard_n:
            shard_err = f"shard {shard_k}/{shard_n} is outside the shard table"
        if shard_err:
            print(f"FAIL {shard_err}")
            print("=== 0 passed, 1 failed ===")
            sys.exit(1)
        wanted = SHARD_GROUPS[shard_k - 1]
        print(f"war probe shard {shard_k}/{shard_n}: sections {wanted}")
    else:
        wanted = ALL_SECTIONS

    check("shard table covers every section exactly once",
          sorted("".join(SHARD_GROUPS)) == sorted(ALL_SECTIONS),
          f"groups {SHARD_GROUPS} vs sections {ALL_SECTIONS}")
    if "A" in wanted:
        section_a(conn, we)
    if "B" in wanted:
        section_b(conn, we, wc)
    if "C" in wanted:
        section_c(conn, we, snap)
    if "D" in wanted:
        section_d(conn, we, snap)
    if "E" in wanted:
        section_e(conn, we, wc, snap)
    if "F" in wanted:
        section_f(conn, we, snap)
    if "G" in wanted:
        section_g(conn, we, snap)
    if "H" in wanted:
        section_h(conn, we, snap)
    if "I" in wanted:
        section_i(conn, we, snap)
    if "J" in wanted or "K" in wanted:
        jstate = section_j(conn, we, snap) if "J" in wanted else None
        if "K" in wanted:
            section_k(conn, we, snap, jstate)
        else:
            world_restore(conn, snap)
    if "M" in wanted:
        section_m(conn, we, snap)
    if "N" in wanted:
        section_n(conn, we, snap)
    if "O" in wanted:
        section_o(conn, we, snap)
    if "P" in wanted:
        section_p(conn, we, snap)
    if "V" in wanted:
        section_v(conn, we, snap)
    if "W" in wanted:
        section_w(conn, we, snap)
    if "X" in wanted:
        section_x(conn, we, snap)
    if "Y" in wanted:
        section_y(conn, we, snap)
    if "Z" in wanted:
        section_z(conn, we, snap)
    if "Q" in wanted:
        section_q(conn, we, snap)
    if "R" in wanted:
        section_r(conn, we, snap)
    if "T" in wanted:
        section_t(conn, we, snap)
    if "U" in wanted:
        section_u(conn, we, snap)
    if "S" in wanted:
        section_s(conn, we, snap)   # lands deaths — stays beside L
    if "L" in wanted:
        section_l(conn, we, snap)   # LAST: it lands real deaths in the copy

    if "0" in wanted:
        # The decade runs on its OWN pristine copy of the world (see
        # pacing_world_copy), never on the shared connection: other sections'
        # pollution would move the numbers, and a world_restore on a world
        # that has run a decade of daily passes dies in Kuzu 0.11.3 (the
        # first scan of the OCCUPIED_BY rel table is a native access
        # violation). It stays last because it is the heaviest.
        section_pacing(we, pacing_world)

    # The identity tripwire: the crank-BOTH era must never return.
    from db.probe_harness import assert_single_identity
    assert_single_identity()

    print(f"=== {PASS} passed, {FAIL} failed ===")
    sys.exit(1 if FAIL else 0)


if __name__ == "__main__":
    main()
