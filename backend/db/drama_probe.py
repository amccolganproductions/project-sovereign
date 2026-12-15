"""
Headless drama-engine determinism harness (P7 D1+D2).

Asserts what no screenshot can:
  1. CATCH-UP EQUIVALENCE — 7 daily ensure_seeded calls produce the same
     drama state AND world state (gold, roles, edges, hires) as one 7-day
     jump. Consequences included: the day loop IS catch-up.
  2. RESTART SAFETY — cleared caches + re-run seeds nothing new.
  3. SPREAD MONOTONICITY — knowledge never goes down, incl. across anchors.
  4. ORACLE PURITY — pools/targets stable across calls.
  5. FORCED ARCS — embezzlement, courtship, and poison plots driven through
     the real day loop reach their terminal states with the right
     consequences, idempotently, and identically under daily vs jump play.
  6. TICK BUDGET — warm drama pass < 150 ms.

Run with the game server STOPPED (embedded Kuzu, single writer):
    backend\\.venv\\Scripts\\python.exe backend\\db\\drama_probe.py
The probe restores clock, characters, edges, and items afterward.
"""
import os
import sys
import time
from datetime import timedelta

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))
os.environ.setdefault("SOVEREIGN_NO_LLM", "1")

import kuzu  # noqa: E402

from db import drama_engine as de  # noqa: E402
from db.ages import ROMANCE_MIN  # noqa: E402
from db.schedule_model import build_castle_pools, castle_room_target  # noqa: E402

# Honor the probe-wrapper convention (run_probe.ps1 copies the active
# world and points SOVEREIGN_WORLD_DIR at the copy); bare runs still use the
# legacy in-tree world, as before.
_wd = os.environ.get("SOVEREIGN_WORLD_DIR")
DB_PATH = (os.path.join(_wd, "world.kuzu") if _wd
           else os.path.join(os.path.dirname(__file__), "kuzu_data"))

SCORED_EDGES = ("OPINION_OF", "TRUST_OF", "FEAR_OF", "ATTRACTION_TO")
FLAG_EDGES = ("IS_RIVAL", "IS_LOVER")


def rows(conn, q, p=None):
    res = conn.execute(q, p or {})
    out = []
    while res.has_next():
        out.append(res.get_next())
    return out


# ---------------------------------------------------------------------------
# World snapshot / restore — consequences touch characters and edges, so the
# equivalence test must reset EVERYTHING between scenarios.
# ---------------------------------------------------------------------------

def world_snapshot(conn):
    chars = {}
    for cid, gold, stress, health, roles in rows(
            conn, "MATCH (c:Character) RETURN c.id, c.gold, c.stress, c.health, c.roles"):
        chars[cid] = [gold or 0, stress or 0, health or 0, tuple(roles or []), None, None]
    for cid, lid in rows(conn, "MATCH (c:Character)-[:LOCATED_IN]->(l:LocationNode) RETURN c.id, l.id"):
        if cid in chars:
            chars[cid][4] = lid
    for cid, lid in rows(conn, "MATCH (c:Character)-[:SLEEPS_AT]->(l:LocationNode) RETURN c.id, l.id"):
        if cid in chars:
            chars[cid][5] = lid
    scored = {}
    for table in SCORED_EDGES:
        for a, b, s in rows(conn, f"MATCH (x:Character)-[r:{table}]->(y:Character) RETURN x.id, y.id, r.score"):
            scored[(table, a, b)] = s or 0
    flags = set()
    for table in FLAG_EDGES:
        for a, b in rows(conn, f"MATCH (x:Character)-[r:{table}]->(y:Character) RETURN x.id, y.id"):
            flags.add((table, a, b))
    items = {r[0] for r in rows(conn, "MATCH (i:ItemNode) RETURN i.id")}
    deeds = {r[0] for r in rows(conn, "MATCH (d:Deed) RETURN d.id")}
    knows = {(r[0], r[1]) for r in rows(
        conn, "MATCH (c:Character)-[:KNOWS_DEED]->(d:Deed) RETURN c.id, d.id")}
    esteem = {}
    for a, b, sc, rp, ad, ro in rows(
            conn, "MATCH (x:Character)-[e:ESTEEM_OF]->(y:Character) "
                  "RETURN x.id, y.id, e.score, e.reproach, e.admires, e.rolled"):
        esteem[(a, b)] = (sc or 0, bool(rp), bool(ad), ro or "")
    plots_set = {r[0] for r in rows(conn, "MATCH (p:PlotNode) RETURN p.id")}
    return {"chars": chars, "scored": scored, "flags": flags, "items": items, "deeds": deeds,
            "knows_deed": knows, "esteem": esteem, "plots": plots_set}


def world_restore(conn, snap):
    now_ids = {r[0] for r in rows(conn, "MATCH (c:Character) RETURN c.id")}
    for cid in now_ids - set(snap["chars"]):
        rows(conn, "MATCH (c:Character {id: $id}) DETACH DELETE c", {"id": cid})
    cur = world_snapshot(conn)
    for cid, want in snap["chars"].items():
        have = cur["chars"].get(cid)
        if not have:
            continue
        if have[:4] != want[:4]:
            conn.execute(
                "MATCH (c:Character {id: $id}) SET c.gold = $g, c.stress = $s, "
                "c.health = $h, c.roles = $r",
                {"id": cid, "g": want[0], "s": want[1], "h": want[2],
                 "r": list(want[3])})
        if have[4] != want[4]:
            rows(conn, "MATCH (c:Character {id: $id})-[r:LOCATED_IN]->() DELETE r", {"id": cid})
            if want[4]:
                conn.execute("MATCH (c:Character {id: $id}), (l:LocationNode {id: $l}) "
                             "CREATE (c)-[:LOCATED_IN]->(l)", {"id": cid, "l": want[4]})
        if have[5] != want[5]:
            rows(conn, "MATCH (c:Character {id: $id})-[r:SLEEPS_AT]->() DELETE r", {"id": cid})
            if want[5]:
                conn.execute("MATCH (c:Character {id: $id}), (l:LocationNode {id: $l}) "
                             "CREATE (c)-[:SLEEPS_AT]->(l)", {"id": cid, "l": want[5]})
    for key in set(cur["scored"]) - set(snap["scored"]):
        t, a, b = key
        rows(conn, f"MATCH (x:Character {{id: $a}})-[r:{t}]->(y:Character {{id: $b}}) DELETE r",
             {"a": a, "b": b})
    for key, s in snap["scored"].items():
        t, a, b = key
        if key not in cur["scored"]:
            conn.execute(f"MATCH (x:Character {{id: $a}}), (y:Character {{id: $b}}) "
                         f"CREATE (x)-[:{t} {{score: $s}}]->(y)", {"a": a, "b": b, "s": s})
        elif cur["scored"][key] != s:
            conn.execute(f"MATCH (x:Character {{id: $a}})-[r:{t}]->(y:Character {{id: $b}}) SET r.score = $s",
                         {"a": a, "b": b, "s": s})
    for key in cur["flags"] - snap["flags"]:
        t, a, b = key
        rows(conn, f"MATCH (x:Character {{id: $a}})-[r:{t}]->(y:Character {{id: $b}}) DELETE r",
             {"a": a, "b": b})
    for key in snap["flags"] - cur["flags"]:
        t, a, b = key
        conn.execute(f"MATCH (x:Character {{id: $a}}), (y:Character {{id: $b}}) "
                     f"CREATE (x)-[:{t}]->(y)", {"a": a, "b": b})
    # The esteem ledger (ESTEEM_OF: score, envy and admiration flags, the rolled traits) is memory too:
    # a flag earned in one pass is not earned again in the next, so the second world of a catch-up
    # comparison would judge the same deed from a different heart.
    for (a_e, b_e) in set(cur["esteem"]) - set(snap["esteem"]):
        rows(conn, "MATCH (x:Character {id: $a})-[e:ESTEEM_OF]->(y:Character {id: $b}) DELETE e",
             {"a": a_e, "b": b_e})
    for (a_e, b_e), (sc, rp, ad, ro) in snap["esteem"].items():
        if (a_e, b_e) not in cur["esteem"]:
            conn.execute("MATCH (x:Character {id: $a}), (y:Character {id: $b}) CREATE (x)-[:ESTEEM_OF "
                         "{score: $s, reproach: $r, admires: $m, rolled: $o}]->(y)",
                         {"a": a_e, "b": b_e, "s": sc, "r": rp, "m": ad, "o": ro})
        elif cur["esteem"][(a_e, b_e)] != (sc, rp, ad, ro):
            conn.execute("MATCH (x:Character {id: $a})-[e:ESTEEM_OF]->(y:Character {id: $b}) "
                         "SET e.score = $s, e.reproach = $r, e.admires = $m, e.rolled = $o",
                         {"a": a_e, "b": b_e, "s": sc, "r": rp, "m": ad, "o": ro})
    # A deed the run minted (a wedding feast the fresh world's calendar holds) is minted ONCE and its
    # reactions fire at the mint: left standing, the second pass of a catch-up comparison finds it
    # already struck and the two worlds fork on the reset, not on the engine.
    # ... and a deed that stood but was LEARNED in the run (a wedding adds its congregation as knowers):
    # a knower's heart moves once per deed, at the learning, so the learning is undone too.
    for cid_k, did_k in cur["knows_deed"] - snap["knows_deed"]:
        rows(conn, "MATCH (c:Character {id: $c})-[r:KNOWS_DEED]->(d:Deed {id: $d}) DELETE r",
             {"c": cid_k, "d": did_k})
    for did in cur["deeds"] - snap["deeds"]:
        rows(conn, "MATCH (d:Deed {id: $d}) DETACH DELETE d", {"d": did})
    for pid in cur["plots"] - snap["plots"]:
        rows(conn, "MATCH (p:PlotNode {id: $id}) DETACH DELETE p", {"id": pid})
    for iid in {r[0] for r in rows(conn, "MATCH (i:ItemNode) RETURN i.id")} - snap["items"]:
        rows(conn, "MATCH (i:ItemNode {id: $id}) DETACH DELETE i", {"id": iid})


def _has_town_roots(conn, fid):
    """Section 5g (town flow) needs a fort whose household either can be
    restaffed from its county's townsfolk or already has town kin. A fort in
    a county with no placeholder townsfolk (a big keep in an empty county)
    can show neither, whatever the engine does - so it is no fort for 5g."""
    from db.household_generator import _local_candidates, _kin_outside, _game_date
    if _local_candidates(conn, fid, _game_date(conn)):
        return True
    kin = 0
    for (kcid,) in rows(conn,
                        "MATCH (f:LocationNode {id: $f})-[:CONTAINS]->(b:LocationNode)"
                        "<-[:LOCATED_IN]-(c:Character) "
                        "WHERE b.type = 'Structure' AND 'Household' IN c.roles "
                        "RETURN c.id", {"f": fid}):
        if _kin_outside(conn, kcid, fid):
            kin += 1
            if kin >= 3:
                return True
    return False


def pick_fort(conn):
    """The fort with the most residents among those that can carry every
    section - castle pools AND town roots. (Falls back to the largest with
    pools alone when no fort has town roots, so the old pick still stands.)"""
    best, best_n = None, 0
    fallback, fallback_n = None, 0
    # a fresh world's keeps are shells with no rooms until first entered: build the player's keep
    # the way the game does (fresh_fixtures), as a played world would already have it
    from db import fresh_fixtures
    fresh_fixtures.materialize_player_fort(conn)
    for fid, in rows(conn, "MATCH (f:LocationNode) WHERE f.type = 'Fortification' "
                           "RETURN f.id ORDER BY f.id"):
        n = rows(conn,
                 "MATCH (f:LocationNode {id: $f})-[:CONTAINS]->(b:LocationNode)<-[:LOCATED_IN]-(c:Character) "
                 "WHERE b.type = 'Structure' RETURN count(c)", {"f": fid})[0][0]
        if n <= fallback_n and n <= best_n:
            continue
        if not build_castle_pools(conn, fid)[0]:
            continue
        if n > fallback_n:
            fallback, fallback_n = fid, n
        if n > best_n and _has_town_roots(conn, fid):
            best, best_n = fid, n
    return (best, best_n) if best else (fallback, fallback_n)


def drama_snapshot(conn, fort_id):
    evs = rows(conn,
               "MATCH (e:EventNode) WHERE e.fort_id = $f "
               "RETURN e.id, e.type, e.template_key, e.state, e.abs_minute, "
               "e.duration_min, e.rumor_t0, e.subject_id, e.target_id, e.room_id, "
               "e.juiciness, e.detail",
               {"f": fort_id})
    pins = rows(conn,
                "MATCH (c:Character)-[r:KNOWS_RUMOR]->(e:EventNode) WHERE e.fort_id = $f "
                "RETURN c.id, e.id, r.learned_minute, r.source, r.distorted",
                {"f": fort_id})
    conns = rows(conn,
                 "MATCH (c:Character)-[r:CONNECTED_TO_EVENT]->(e:EventNode) WHERE e.fort_id = $f "
                 "RETURN c.id, e.id, r.role", {"f": fort_id})
    mems = rows(conn,
                "MATCH (m:MemoryNode)-[:REFERS_TO_EVENT]->(e:EventNode) WHERE e.fort_id = $f "
                "RETURN m.id, m.subjective_summary, m.current_time", {"f": fort_id})
    plts = rows(conn,
                "MATCH (p:PlotNode) WHERE p.court_id = $f "
                "RETURN p.id, p.kind, p.aim, p.state, p.started_min, p.ripe_min, "
                "p.last_step_min, p.leader_id, p.target_id, p.strength, p.secrecy, p.detail",
                {"f": fort_id})
    return (sorted(map(tuple, evs)), sorted(map(tuple, pins)),
            sorted(map(tuple, conns)), sorted(map(tuple, mems)),
            sorted(map(tuple, plts)))


def wipe_drama(conn, fort_id):
    for eid, in rows(conn, "MATCH (e:EventNode) WHERE e.fort_id = $f RETURN e.id",
                     {"f": fort_id}):
        rows(conn, "MATCH (m:MemoryNode)-[:REFERS_TO_EVENT]->(e:EventNode {id: $e}) DETACH DELETE m",
             {"e": eid})
        rows(conn, "MATCH (i:ItemNode {id: $i}) DETACH DELETE i", {"i": f"itm_{eid}"})
        rows(conn, "MATCH (e:EventNode {id: $e}) DETACH DELETE e", {"e": eid})
    for pid, in rows(conn, "MATCH (p:PlotNode) WHERE p.court_id = $f RETURN p.id",
                     {"f": fort_id}):
        rows(conn, "MATCH (p:PlotNode {id: $p}) DETACH DELETE p", {"p": pid})
    blob = de._fort_blob(conn, fort_id)
    for key in ("drama_seeded_until", "pending_hire_queue", "pending_hires"):
        blob.pop(key, None)
    de._write_fort_blob(conn, fort_id, blob)
    reset_caches()


def reset_caches():
    de._drift_memo.clear()
    de._rumors_about_cache.clear()
    de._events_cache["key"] = None
    de._events_cache["rows"] = []
    de._GAOL_PICKS.clear()   # cells picked by apply_gaol, laid over the live map for 120 min
    # the esteem door's per-day tally (its own probe helper): a second pass over the SAME game day
    # would otherwise find the day's allowance already spent by the first
    from db import virtues
    virtues.reset_tallies()
    # affect's in-process memos likewise: its comfort ledger is keyed (soul, kind, hour) and a hit
    # returns WITHOUT writing, so the second pass's feast/meal relief never landed (stress +8)
    from db import affect
    affect.reset_memo()


def set_clock(conn, d, minutes):
    rows(conn, "MATCH (g:GameState) SET g.current_date = $d, g.current_time = $t",
         {"d": d, "t": int(minutes)})


def full_reset(conn, fort, world0, d0, m0):
    wipe_drama(conn, fort)
    world_restore(conn, world0)
    if "fort_blob" in world0:
        rows(conn, "MATCH (l:LocationNode {id: $id}) SET l.blob = $b",
             {"id": fort, "b": world0["fort_blob"]})
    set_clock(conn, d0, m0)
    reset_caches()


# BEFORE THE SUMMONS LEAD, NOT ON THE HOUR. These passes used to tick at 540 —
# 09:00, which is COUNCIL_HOUR exactly — and that is the one minute guaranteed to
# put the two paths into different branches of council_session._seat_the_hour:
#
#   daily    seeds each day AT 09:00, so `now <= at_abs - CALL_LEAD_MIN`
#            (540 <= 510) is false, the table cannot be summoned in time, and
#            the sitting is legitimately pushed to the next clear hour, 10:00.
#   catch-up seeds days 1..6 from day 7, where each is a day already ENDED, and
#            a finished day keeps its canonical hour untouched.
#
# So the equivalence check was not measuring catch-up against daily at all — it
# was measuring the LATE-SEED RULE against its own absence, and reporting a
# 60-minute difference forever. That rule is not a bug to be fixed: its
# docstring records what it prevents, the first council of every new world
# being born in the past, dead on the calendar and never gathering.
# Ticking at 08:00 puts BOTH paths ahead of the lead, where the thing under test
# is what the check actually claims to test: that catching up does not fork the
# world.
SEED_MIN = 480

def run_days(conn, fort, d0, n, daily=True):
    if daily:
        for i in range(0, n + 1):
            set_clock(conn, d0 + timedelta(days=i), SEED_MIN)
            de.ensure_seeded(conn, fort)
    else:
        set_clock(conn, d0, SEED_MIN)
        de.ensure_seeded(conn, fort)
        set_clock(conn, d0 + timedelta(days=n), SEED_MIN)
        de.ensure_seeded(conn, fort)


def load_thread(conn, th_id):
    r = rows(conn,
             "MATCH (e:EventNode {id: $id}) RETURN e.id, e.template_key, e.subject_id, "
             "e.target_id, e.state, e.juiciness, e.abs_minute, e.duration_min, "
             "e.rumor_t0, e.is_public, e.room_id, e.room_name, e.detail, "
             "e.created_date, e.type", {"id": th_id})
    if r:
        return de._row_to_ev(r[0])
    return de._load_thread_or_plot_ev(conn, th_id)


def main():
    db = kuzu.Database(DB_PATH)
    conn = kuzu.Connection(db)
    de.ensure_schema(conn)
    from db import plots as _plots_init
    _plots_init.ensure_schema(conn)
    # The told-before-tried rule (told_gate_probe's) hides from the lord's moot
    # every case he was never told of, once a world's daily word has run
    # (`told_seeded`). This probe is about the drama, not that rule: strip the
    # stamp so the player-soke plot is judged the same on every world.
    from db import matters as _mt
    from db import justice_engine as _jeq
    _mt.save_matters_state(conn, {k: v for k, v in
                                  _mt.load_matters_state(conn).items()
                                  if k not in ("told_seeded", "daily_word_day",
                                               "daily_word_mail_min")})
    _jeq._told_armed.clear()

    fort, staff = pick_fort(conn)
    assert fort, "no staffed fort with plan rooms found"
    print(f"[probe] fort {fort} ({staff} residents)")

    d0, m0 = de.game_clock(conn)
    assert d0, "no GameState clock"
    world0 = world_snapshot(conn)
    _blob_row = rows(conn, "MATCH (l:LocationNode {id: $id}) RETURN l.blob", {"id": fort})
    world0["fort_blob"] = _blob_row[0][0] if _blob_row and _blob_row[0][0] else "{}"
    print(f"[probe] clock anchor {d0} {m0}min; world snapshot "
          f"({len(world0['chars'])} chars, {len(world0['scored'])} scored edges)")
    failures = []
    # Counted so this probe can print run_probes' summary contract. It never
    # did, so the batch runner — which reads the exact line "N passed, M failed"
    # and calls its ABSENCE a crash — has always filed this probe as CRASHED,
    # green or red, and it has no baseline entry at all. A failing check was
    # therefore indistinguishable from a probe that died on import.
    passes = []

    def check(name, cond, detail=""):
        if cond:
            passes.append(name)
            print(f"[probe] PASS {name}")
        else:
            failures.append(f"{name} {detail}")
            print(f"[probe] FAIL {name} {detail}")

    try:
        # ---- 1. catch-up equivalence (drama + world) ---------------------
        full_reset(conn, fort, world0, d0, m0)
        run_days(conn, fort, d0, 7, daily=True)
        snap_a, wsnap_a = drama_snapshot(conn, fort), world_snapshot(conn)

        full_reset(conn, fort, world0, d0, m0)
        run_days(conn, fort, d0, 7, daily=False)
        snap_b, wsnap_b = drama_snapshot(conn, fort), world_snapshot(conn)

        same_drama = snap_a == snap_b
        same_world = (wsnap_a["chars"] == wsnap_b["chars"]
                      and wsnap_a["scored"] == wsnap_b["scored"]
                      and wsnap_a["flags"] == wsnap_b["flags"]
                      and wsnap_a["items"] == wsnap_b["items"])
        check("catch-up equivalence (drama)", same_drama,
              f"({len(snap_a[0])}ev/{len(snap_b[0])}ev)")
        check("catch-up equivalence (world)", same_world)
        if not same_drama:
            for name, a, b in (("events", snap_a[0], snap_b[0]),
                               ("pins", snap_a[1], snap_b[1])):
                oa = [x for x in a if x not in b][:2]
                ob = [x for x in b if x not in a][:2]
                if oa or ob:
                    print(f"  [diff] {name}: A-only {oa} | B-only {ob}")
        if not same_world:
            for cid in set(wsnap_a["chars"]) | set(wsnap_b["chars"]):
                if wsnap_a["chars"].get(cid) != wsnap_b["chars"].get(cid):
                    print(f"  [diff] char {cid}: A={wsnap_a['chars'].get(cid)} "
                          f"B={wsnap_b['chars'].get(cid)}")
                    break
            for part in ("scored", "flags", "items"):
                a_set = (set(wsnap_a[part].items())
                         if isinstance(wsnap_a[part], dict) else wsnap_a[part])
                b_set = (set(wsnap_b[part].items())
                         if isinstance(wsnap_b[part], dict) else wsnap_b[part])
                oa, ob = list(a_set - b_set)[:3], list(b_set - a_set)[:3]
                if oa or ob:
                    print(f"  [diff] {part}: A-only {oa} | B-only {ob}")
        if same_drama and len(snap_a[0]) == 0:
            failures.append("equivalence vacuous — zero events")

        # ---- 2. restart safety -------------------------------------------
        before = drama_snapshot(conn, fort)
        reset_caches()
        de.ensure_seeded(conn, fort)
        check("restart re-seed no-op", before == drama_snapshot(conn, fort))

        # ---- 3. spread monotonicity --------------------------------------
        ev = {"state": "rumor", "rumor_t0": 1_000_000, "juiciness": 6, "detail_obj": {}}
        ts = [1_000_000 + k * 360 for k in range(40)]
        base = [de.spread(ev, t) for t in ts]
        s_q = de.spread(ev, 1_003_000)
        anch_ev = dict(ev, detail_obj={"curve": [{"t": 1_003_000, "s": s_q, "slope_mult": 0.5}]})
        anch = [de.spread(anch_ev, t) for t in ts]
        mono = (all(y >= x - 1e-9 for x, y in zip(base, base[1:]))
                and all(y >= x - 1e-9 for x, y in zip(anch, anch[1:])))
        cont = abs(de.spread(anch_ev, 1_003_000) - s_q) < 0.02
        check("spread monotonic + continuous", mono and cont, f"mono={mono} cont={cont}")

        # ---- 4. oracle purity --------------------------------------------
        p1, p2 = build_castle_pools(conn, fort), build_castle_pools(conn, fort)
        roster = de._load_roster(conn, fort)
        sample = roster[:20]
        t1 = [castle_room_target(m["cid"], m["role_key"], 14, "p", p1[0], p1[1], m["bed"]) for m in sample]
        t2 = [castle_room_target(m["cid"], m["role_key"], 14, "p", p2[0], p2[1], m["bed"]) for m in sample]
        check("oracle pools + targets stable", p1 == p2 and t1 == t2)

        # ---- 5a. forced embezzlement arc ----------------------------------
        full_reset(conn, fort, world0, d0, m0)
        roster = de._load_roster(conn, fort)
        lord = de._fort_lord(conn, fort)
        keeper = next((m for m in roster
                       if m["role_key"] in ("steward", "butler", "pantler")
                       and lord and m["cid"] != lord["cid"]), None)
        if keeper and lord:
            th_id = de._create_thread(conn, fort, d0, "embezzlement", keeper, lord)
            run_days(conn, fort, d0, 12, daily=True)
            th = load_thread(conn, th_id)
            emb_daily = drama_snapshot(conn, fort)
            emb_world = world_snapshot(conn)
            terminal = th and th["state"] in ("exposed", "culminated")
            check("embezzlement reaches terminal state", terminal,
                  f"state={th and th['state']}")
            if th and th["state"] == "exposed":
                crow = de._char_row(conn, keeper["cid"])
                stripped = keeper["role_key"] != __import__("db.household_generator",
                                                            fromlist=["role_key_of"]).role_key_of(crow["roles"])
                check("dismissal stripped the post", stripped, f"roles={crow['roles']}")
                gaoled = th["detail_obj"].get("gaol") is not None
                if gaoled:
                    mid = th["detail_obj"]["gaol"]["until"] - 1440
                    set_clock(conn, de.date_of_abs(mid), mid % 1440)
                    ov = de.live_overrides(conn, fort)
                    check("gaol override holds the prisoner",
                          ov.get(keeper["cid"]) == th["detail_obj"]["gaol"]["room"])
                    still_resident = bool(rows(
                        conn,
                        "MATCH (f:LocationNode {id: $f})-[:CONTAINS]->(b:LocationNode)"
                        "<-[:LOCATED_IN]-(c:Character {id: $c}) WHERE b.type = 'Structure' "
                        "RETURN c.id", {"f": fort, "c": keeper["cid"]}))
                    check("gaoled culprit still in roster", still_resident)
                else:
                    gone = not rows(
                        conn,
                        "MATCH (f:LocationNode {id: $f})-[:CONTAINS]->(b:LocationNode)"
                        "<-[:LOCATED_IN]-(c:Character {id: $c}) WHERE b.type = 'Structure' "
                        "RETURN c.id", {"f": fort, "c": keeper["cid"]})
                    check("dismissed culprit went home", gone)
                blob = de._fort_blob(conn, fort)
                check("replacement hired (queue drained)",
                      not blob.get("pending_hire_queue"))
                skimmed = th["detail_obj"].get("skimmed", 0)
                check("gold actually moved", skimmed > 0, f"skimmed={skimmed}")

            # idempotence: advancing again changes nothing
            set_clock(conn, d0 + timedelta(days=12), 540)
            de.ensure_seeded(conn, fort)
            check("consequence idempotence",
                  drama_snapshot(conn, fort) == emb_daily
                  and world_snapshot(conn)["chars"] == emb_world["chars"])

            # daily vs jump with a consequence-bearing arc in play
            full_reset(conn, fort, world0, d0, m0)
            de._create_thread(conn, fort, d0, "embezzlement", keeper, lord)
            run_days(conn, fort, d0, 12, daily=False)
            emb_jump = drama_snapshot(conn, fort)
            wj = world_snapshot(conn)["chars"]
            same_d = emb_jump == emb_daily
            same_w = wj == emb_world["chars"]
            check("forced-arc catch-up equivalence", same_d and same_w)
            if not same_d:
                for name, a, b in zip(("events", "pins", "conn", "mems"),
                                      emb_daily, emb_jump):
                    oa = [x for x in a if x not in b][:2]
                    ob = [x for x in b if x not in a][:2]
                    if oa or ob:
                        print(f"  [arc-diff] {name}: daily-only {oa}")
                        print(f"  [arc-diff] {name}: jump-only {ob}")
            if not same_w:
                for cid in set(emb_world["chars"]) | set(wj):
                    if emb_world["chars"].get(cid) != wj.get(cid):
                        print(f"  [arc-diff] char {cid}: daily={emb_world['chars'].get(cid)} jump={wj.get(cid)}")
        else:
            print("[probe] SKIP embezzlement (no keeper/lord)")

        # ---- 5b. forced courtship arc -------------------------------------
        full_reset(conn, fort, world0, d0, m0)
        roster = de._load_roster(conn, fort)
        adults = [m for m in roster if m["age"] >= ROMANCE_MIN]
        if len(adults) >= 2:
            a, b = adults[0], adults[1]
            th_id = de._create_thread(conn, fort, d0, "courtship", a, b)
            run_days(conn, fort, d0, 9, daily=True)
            th = load_thread(conn, th_id)
            outcome = th and th["detail_obj"].get("flags", {}).get("outcome")
            check("courtship culminates with an answer",
                  th and th["state"] == "culminated" and outcome in ("lovers", "rebuffed"),
                  f"state={th and th['state']} outcome={outcome}")
            if outcome == "lovers":
                lov = rows(conn,
                           "MATCH (x:Character {id: $a})-[r:IS_LOVER]-(y:Character {id: $b}) RETURN r",
                           {"a": a["cid"], "b": b["cid"]})
                check("lovers edge written", bool(lov))
        else:
            print("[probe] SKIP courtship (roster too small)")

        # ---- 5c. forced poison plot ---------------------------------------
        full_reset(conn, fort, world0, d0, m0)
        roster = de._load_roster(conn, fort)
        adults = [m for m in roster if m["age"] >= 16]
        if len(adults) >= 4:
            a, b = adults[2], adults[3]
            th_id = de._create_thread(conn, fort, d0, "poison_plot", a, b)
            from db import plots as _plots_5c
            raw_ev_5c = rows(conn, "MATCH (e:EventNode {id: $id}) RETURN e.id", {"id": th_id})
            check("poison plot stored on PlotNode (no drama_thread EventNode)",
                  _plots_5c.get_plot(conn, th_id) is not None and not raw_ev_5c)
            run_days(conn, fort, d0, 12, daily=True)
            th = load_thread(conn, th_id)
            state = th and th["state"]
            check("poison plot reaches terminal state",
                  state in ("exposed", "culminated"), f"state={state}")
            vrow = de._char_row(conn, b["cid"])
            v0 = world0["chars"].get(b["cid"], [0, 0, 0])[2]
            if state == "exposed" and not th["detail_obj"].get("flags", {}).get("culminated"):
                check("foiled plot leaves the victim standing",
                      vrow["health"] == v0, f"{v0}->{vrow['health']}")
                # Justice M1 / C5a: on the player's own soke the plotter is
                # HELD for the lord's court - the weekly moot (a commoner),
                # or the shire (a noble). The moot dooms him at its next
                # sitting, which the lord never attended: the Chancellor's
                # keyed die lands it. Elsewhere: summary gaol at exposure.
                # (Crimes & Punishment C3: an exposure is pressing by nature
                # - _soke_defers mints the case 'accused', never a
                # 'grievance' - so the moot's docket, which now reads ONLY
                # the pressed, still hears it: the doom below is the proof.)
                soke = False
                try:
                    from db import justice_engine as _je
                    soke = _je.player_holds_soke(conn, fort)
                except Exception:
                    pass
                if soke:
                    from db import justice_engine as _je2
                    from db import justice_model as _jm
                    from db import moot_session as _ms
                    exp_day = th["detail_obj"].get("flags", {}).get(
                        "exposed_at", 0) // 1440
                    # a full week past the exposure: a Friday sat in it
                    days_more = (exp_day - d0.toordinal() + 9)
                    run_days(conn, fort, d0, max(12, days_more), daily=True)
                    last = d0 + timedelta(days=max(12, days_more))
                    set_clock(conn, last, 12 * 60)
                    _ms.sit_overdue(conn, fort, de.now_abs(conn))
                    th = load_thread(conn, th_id)
                    kase = _je2.case_of(conn, f"case_{th_id}")
                    doom = (kase["detail_obj"].get("doom") or {}) \
                        if kase else {}
                    if kase and kase["court"] == "shire":
                        # a noble plotter is bound over to the shire
                        ok = kase["state"] == "bound_over"
                    else:
                        ok = doom.get("by") == "moot"
                    # The moot's keyed die may ACQUIT (compurgation is a
                    # weight on the die, never a fixed verdict; who swears
                    # for him depends on the world). What is pinned: the moot
                    # dooms the case, and a plotter it does not acquit is held.
                    acquitted = doom.get("kind") == "acquitted"
                    # A poisoning is a BLOOD wrong: its doom is the wergild to the kin (what the purse
                    # cannot bear standing as debt), and the cells only for a red hand
                    # (justice_engine, class "blood"). A plotter owing the blood-price is doomed, not freed.
                    wergild = (doom.get("kind") == "guilty_wergild"
                               and int(doom.get("paid") or 0) + int(doom.get("owed") or 0) > 0)
                    if wergild:
                        # its OWN check: nobody is gaoled here, so nothing may pass as "gaoled"
                        check("a poisoner is doomed to the blood-price",
                              kase is not None and ok,
                              f"case={kase and kase['state']}/"
                              f"{kase and kase['court']} doom={doom}")
                    else:
                        check("plotter gaoled",
                              (th["detail_obj"].get("gaol") is not None or acquitted)
                              and kase is not None and ok,
                              f"case={kase and kase['state']}/"
                              f"{kase and kase['court']} doom={doom}")
                else:
                    check("plotter gaoled",
                          th["detail_obj"].get("gaol") is not None)
            elif state == "culminated":
                # conditions.add floors a hit at health 10 (max(10, cur - cost))
                check("victim gravely ill", vrow["health"] <= max(10, v0 - 50) + 1,
                      f"{v0}->{vrow['health']}")
        else:
            print("[probe] SKIP poison (roster too small)")

        # ---- 5d. caught_lord: you are not exempt ---------------------------
        full_reset(conn, fort, world0, d0, m0)
        roster = de._load_roster(conn, fort)
        prow = rows(conn, "MATCH (c:Character) WHERE 'Player' IN c.roles RETURN c.id")
        pid = prow[0][0] if prow else None
        bed = rows(conn, "MATCH (c:Character {id: $p})-[:SLEEPS_AT]->(r:LocationNode) RETURN r.id",
                   {"p": pid}) if pid else []
        if pid and bed and len(roster) >= 2:
            bed_room = bed[0][0]
            lover, witness = roster[0], roster[1]
            conn.execute("MATCH (a:Character {id: $a}), (b:Character {id: $b}) "
                         "CREATE (a)-[:IS_LOVER]->(b)", {"a": pid, "b": lover["cid"]})
            midnight = de.abs_of(d0, 23 * 60)
            set_clock(conn, d0, 23 * 60)
            locations = {pid: bed_room, lover["cid"]: bed_room,
                         witness["cid"]: bed_room}
            res = de.check_caught_lord(conn, fort, locations, roster, pid, midnight)
            ok = False
            if res:
                ev = load_thread(conn, res["event_id"])
                pinned = rows(conn,
                              "MATCH (c:Character {id: $c})-[r:KNOWS_RUMOR]->(e:EventNode {id: $e}) RETURN r",
                              {"c": witness["cid"], "e": res["event_id"]})
                ok = bool(ev and ev["subject_id"] == pid
                          and ev["state"] == "rumor" and pinned)
            check("caught_lord fires, about YOU, witness pinned", ok)
        else:
            print("[probe] SKIP caught_lord (no player bed)")

        # ---- 5e. rumors hop person-to-person with a source chain ----------
        full_reset(conn, fort, world0, d0, m0)
        run_days(conn, fort, d0, 3, daily=True)
        roster = de._load_roster(conn, fort)
        hop_ok = False
        base_min = de.abs_of(d0 + timedelta(days=3), 600)
        for ev in de._active_events(conn):
            if hop_ok or ev["fort_id"] != fort:
                continue
            tellers = rows(conn,
                           "MATCH (c:Character)-[r:KNOWS_RUMOR]->(e:EventNode {id: $e}) RETURN c.id",
                           {"e": ev["id"]})
            teller_ids = {t[0] for t in tellers}
            teller = next((m for m in roster if m["cid"] in teller_ids), None)
            listener = next(
                (m for m in roster
                 if m["cid"] not in teller_ids
                 and m["cid"] not in (ev["subject_id"], ev["target_id"])
                 and not de.knows(conn, m["cid"], ev, base_min)),
                None)
            if not (teller and listener):
                continue
            for x, y in ((teller, listener), (listener, teller)):
                conn.execute(  # they get along: the chat gate opens both ways
                    "MATCH (a:Character {id: $a}), (b:Character {id: $b}) "
                    "CREATE (a)-[:OPINION_OF {score: 60}]->(b)",
                    {"a": x["cid"], "b": y["cid"]})
            locs = {teller["cid"]: "hoproom", listener["cid"]: "hoproom"}
            pair = [teller, listener]
            for k in range(80):
                de.mechanical_chats(conn, fort, locs, pair, base_min + k)
                pin = rows(conn,
                           "MATCH (c:Character {id: $c})-[r:KNOWS_RUMOR]->(e:EventNode {id: $e}) "
                           "RETURN r.source", {"c": listener["cid"], "e": ev["id"]})
                if pin:
                    hop_ok = pin[0][0] == teller["cid"]
                    break
        # THE GOSSIP LANE IS SHUT (2026-09-03, RUMOR_TOPIC_ODDS = 0.0).
        # Servants no longer pass a rumour hand to hand; the user asked for
        # the gossip engine gone pending a rebuild. So the assertion inverts:
        # eighty ticks of two well-disposed souls in one room must move
        # NOTHING. Restore RUMOR_TOPIC_ODDS above zero and this flips back.
        check("no rumour hops: the gossip lane is shut", not hop_ok)

        # ---- 5f. the actor loop (understudy parity) ------------------------
        from db import idle_engine as ie
        full_reset(conn, fort, world0, d0, m0)
        ie._notes.clear()
        ie._pending_decisions.clear()
        ie._live_approaches.clear()   # an empty court: arrivals stage freely
        roster = de._load_roster(conn, fort)
        prow = rows(conn, "MATCH (c:Character) WHERE 'Player' IN c.roles RETURN c.id")
        pid = prow[0][0] if prow else None
        if pid and len(roster) >= 3:
            # A Vengeful heart with a fresh grievance DECIDES on a scheme.
            avenger, wronger = roster[0], roster[1]
            ctx = {
                "cid": avenger["cid"], "name": avenger["name"],
                "role": "steward", "traits": ["Vengeful", "Schemer"],
                "goals": [], "personality": "", "room": "proberoom",
                "co_present": [], "arc": None,
                "grudge": {"cid": wronger["cid"], "name": wronger["name"],
                           "over": "harsh_master"},
                "flame": None, "player_grudge": False,
                "now_min": de.abs_of(d0, 600), "fort_id": fort,
            }
            decision = ie._decide_understudy(ctx)
            check("understudy decides from pressure, not dice",
                  decision["intent"] in ("begin_scheme", "brood",
                                         "confront_person", "confront_player"),
                  decision["intent"])
            if decision["intent"] != "begin_scheme":
                decision = {"intent": "begin_scheme", "target": ctx["grudge"],
                            "doing": "forced for the probe",
                            "again_hours": 12}
            set_clock(conn, d0, 600)
            ie._execute(conn, fort, ctx, decision, {pid: "nowhere"}, pid, [])
            willed = rows(conn,
                          "MATCH (p:PlotNode) WHERE p.id STARTS WITH 'thw_' "
                          "AND p.court_id = $f RETURN p.id, p.kind, p.aim, p.state",
                          {"f": fort})
            willed_ev = rows(conn,
                             "MATCH (e:EventNode) WHERE e.id STARTS WITH 'thw_' "
                             "AND e.fort_id = $f AND e.type = 'drama_thread' RETURN e.id",
                             {"f": fort})
            check("willed arc created as a pin",
                  bool(willed) and not willed_ev,
                  str([w[:3] for w in willed]))
            if willed:
                run_days(conn, fort, d0, 8, daily=True)
                beats = rows(conn,
                             "MATCH (e:EventNode) WHERE e.thread_id = $t RETURN e.id, e.state",
                             {"t": willed[0][0]})
                check("willed arc progresses through the day loop",
                      len(beats) >= 2, f"beats={len(beats)}")

            # The barge-in: a grudge against the LORD confronts him at his door.
            # (v2.2 seekers hunt over ticks; with the lord co-present the search
            # resolves at once via found -> stage the confrontation beat.)
            ctx2 = dict(ctx, cid=roster[2]["cid"], name=roster[2]["name"],
                        grudge={"cid": pid, "name": "the lord", "over": "insult"},
                        player_grudge=True, now_min=de.now_abs(conn))
            locations = {pid: "proberoom_lord", ctx2["cid"]: "proberoom_lord"}
            ie._note_sighting(ctx2["cid"], pid, "proberoom_lord", de.now_abs(conn))
            ie._execute(conn, fort, ctx2,
                        {"intent": "confront_player", "target": None,
                         "doing": "goes to have it out", "again_hours": 12},
                        locations, pid, [])
            arrival = rows(conn,
                           "MATCH (e:EventNode) WHERE e.id STARTS WITH 'evw_arrival_' "
                           "AND e.fort_id = $f RETURN e.room_id, e.subject_id",
                           {"f": fort})
            check("barge-in stages a willed beat at the player's door",
                  bool(arrival) and arrival[0][0] == "proberoom_lord"
                  and arrival[0][1] == ctx2["cid"]
                  and locations[ctx2["cid"]] == "proberoom_lord")
        else:
            print("[probe] SKIP actor loop (no player/roster)")

        # ---- 5g. town flow: kin threads carry the whisper home -------------
        full_reset(conn, fort, world0, d0, m0)
        from db.household_generator import restaff_with_locals, _kin_outside
        swapped = restaff_with_locals(conn, fort)
        # Once the REAL world has been restaffed (flag burned in the live
        # blob, kin already threading into town), a fresh run rightly swaps
        # 0 — the invariant is the post-condition, not the transition:
        # common posts are held by people whose family lives outside.
        kin_staffed = 0
        for (kcid,) in rows(conn,
                            "MATCH (f:LocationNode {id: $f})-[:CONTAINS]->(b:LocationNode)"
                            "<-[:LOCATED_IN]-(c:Character) "
                            "WHERE b.type = 'Structure' AND 'Household' IN c.roles "
                            "RETURN c.id", {"f": fort}):
            if _kin_outside(conn, kcid, fort):
                kin_staffed += 1
                if kin_staffed >= 3:
                    break
        check("county families hold the fort's posts (swapped now or before)",
              swapped > 0 or kin_staffed >= 3,
              f"swapped={swapped} kin_staffed={kin_staffed}")
        run_days(conn, fort, d0, 6, daily=True)
        _CEREMONY = ("wedding_rite", "feast_revel", "blot_ceremony", "baptism_rite", "feast_rite",
                     "holy_service")
        town_ev, town_kin_pin, town_tpl = None, None, None
        for r in rows(conn,
                      "MATCH (e:EventNode) WHERE e.fort_id = $f AND e.type = 'drama_beat' "
                      "RETURN e.id, e.detail, e.template_key", {"f": fort}):
            try:
                det = __import__("json").loads(r[1] or "{}")
            except ValueError:
                continue
            if det.get("flags", {}).get("town_pinned") and det.get("kin_carrier"):
                if r[2] in _CEREMONY:
                    continue        # a ceremony is deed-born, not the seeder: keep looking
                town_ev, town_det, town_tpl = r[0], det, r[2]
                break
        # THE SEEDER MINTS NOTHING NOW, so six days produce no town-pinned
        # beat to test. The town-leak clock and reach_of below are NOT dead
        # code -- a REAL beat (a deed, a death, a caught crime) still carries
        # them through advance_states -- but this section drove them from a
        # SEEDED beat, and there are none. Asserted the other way round so the
        # silence is a claim rather than a gap; the block beneath still runs
        # in full if a beat ever appears.
        # A fresh world's own calendar can hold a wedding inside the six days: its rite and feast
        # are REAL deed-born beats (ceremony templates), not the seeder's. Only a non-ceremony
        # town-pinned beat would be the seeder minting again.
        check("six days of the silent seeder mint no beat to leak",
              town_ev is None, f"town_ev={town_ev} template={town_tpl}")
        if town_ev:
            pins = rows(conn,
                        "MATCH (c:Character)-[r:KNOWS_RUMOR]->(e:EventNode {id: $e}) "
                        "RETURN c.id, r.source, r.learned_minute", {"e": town_ev})
            carrier = town_det["kin_carrier"]
            kin_pin = next((p for p in pins if p[1] == carrier), None)
            check("the kin heard it FROM their family in the castle",
                  bool(kin_pin) and kin_pin[2] == town_det["t0_town"])
            if kin_pin:
                outside = not rows(
                    conn,
                    "MATCH (f:LocationNode {id: $f})-[:CONTAINS]->(b:LocationNode)"
                    "<-[:LOCATED_IN]-(c:Character {id: $c}) WHERE b.type = 'Structure' "
                    "RETURN c.id", {"f": fort, "c": kin_pin[0]})
                check("the pinned kin lives in town, not the castle", outside)
                ev_obj = load_thread(conn, town_ev)
                ev_obj["fort_id"] = fort
                r_kin = de.reach_of(conn, kin_pin[0], ev_obj,
                                    town_det["t0_town"] + 60)
                r_before = de.reach_of(conn, kin_pin[0], ev_obj,
                                       town_det["t0_town"] - 600)
                check("kin reach: 0.9 after t0_town, silent before",
                      r_kin == 0.9 and r_before == 0.0,
                      f"after={r_kin} before={r_before}")

        # ---- 6. warm budget ------------------------------------------------
        start = time.perf_counter()
        de.ensure_seeded(conn, fort)
        warm_ms = (time.perf_counter() - start) * 1000
        check("warm drama pass < 150ms", warm_ms < 150, f"{warm_ms:.1f}ms")

    finally:
        full_reset(conn, fort, world0, d0, m0)
        print(f"[probe] cleaned up; clock restored to {d0} {m0}min")

    # The contract line FIRST, and on both paths — run_probes parses this and
    # nothing else, and treats its absence as a crash.
    print(f"\n{len(passes)} passed, {len(failures)} failed")
    if failures:
        # "FAILED:" + indented names, because that is the block run_probes
        # parses. Its other route matches a line STARTING with "FAIL", and every
        # line this probe prints starts with "[probe]" — so the batch report
        # said only "unnamed failure" and the reader had to open the log.
        print("FAILED:")
        for f in failures:
            print(f"  {f}")
        sys.exit(1)
    print("[probe] ALL GREEN")


if __name__ == "__main__":
    main()
