"""
NPC familiarity & station names probe (THE WORD — W1).

Checks:
  (a) NPC kin pair -> tier 2, known_keys >= PLAIN_KEYS + CLOSE_KIN_KEYS with
      no KNOWS_FACT edges
  (b) NPC friends (IS_FRIEND) -> tier 2 with PLAIN_KEYS (plus IS_LOVER,
      storied IS_RIVAL, and serves_cid both ways)
  (c) an NPC pair with opinion 90 / trust 70 and no bond and not co-workers ->
      tier 1 now (the warmth bypass is gone)
  (d) after seed_npc_circles, a co-worker pair has 2 fact edges + 3 implied >=
      FACTS_FOR_INNER and >= 180 minutes -> tier 2; running it twice writes
      nothing new
  (e) the PLAYER's tier and learned_facts toward 10 sampled souls are
      identical before and after seed_npc_circles and ensure_station_names
  (f) after ensure_station_names a commoner knows its ruler's name, via
      'station', and a second run adds nothing (plus station_names_for)
  (g) edge counts written by both seeds are printed (scale)

Run with the game server STOPPED, on a world COPY:
    backend\\.venv\\Scripts\\python.exe backend\\db\\run_probes.py --probe npc_familiarity_probe
"""
import os
import sys

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))
os.environ.setdefault("SOVEREIGN_NO_LLM", "1")

_wd = os.environ.get("SOVEREIGN_WORLD_DIR")
if not _wd:
    print("REFUSING to run: SOVEREIGN_WORLD_DIR unset — use run_probes.py "
          "(the live world must never be opened by a probe).")
    sys.exit(2)

import kuzu  # noqa: E402

from db import familiarity as fam  # noqa: E402
from db import lieges  # noqa: E402
from db import name_knowledge as nk  # noqa: E402
from db import schema  # noqa: E402

DB_PATH = os.path.join(_wd, "world.kuzu")

db = kuzu.Database(DB_PATH)
conn = kuzu.Connection(db)
schema.ensure_migrations(conn)
fam.ensure_schema(conn)
nk.ensure_schema(conn)

PASSED, FAILED = [], []


def check(name, cond, detail=""):
    (PASSED if cond else FAILED).append(name)
    print(("PASS " if cond else "FAIL ") + name
          + (f" — {detail}" if detail and not cond else ""))


def rows(q, p=None):
    res = conn.execute(q, p or {})
    out = []
    while res.has_next():
        out.append(res.get_next())
    return out


pid = rows("MATCH (p:Character) WHERE 'Player' IN p.roles "
           "RETURN p.id ORDER BY p.id")[0][0]
fam.backfill(conn, now_min=0)

# --- Snapshot 10 sampled souls for the player BEFORE the NPC seeds (e) ------
sample_10 = [
    r[0] for r in rows(
        "MATCH (c:Character) WHERE c.id <> $p "
        "AND coalesce(c.is_dead, false) = false "
        "RETURN c.id ORDER BY c.id LIMIT 10",
        {"p": pid},
    )
]
sample_set = set(sample_10)
player_before = {
    c: (
        fam.tier(conn, pid, c),
        fam.learned_facts(conn, pid, c),
        fam.known_keys_for(conn, pid, [c]).get(c, set()),
        fam.fact_rows(conn, pid, c),
    )
    for c in sample_10
}
player_tiers_before = fam.tiers_for(conn, pid, sample_10)

# --- (a) NPC kin pair -> tier 2, known_keys >= PLAIN+CLOSE, 0 KNOWS_FACT ----
kin_pairs = rows(
    "MATCH (a:Character)-[:IS_PARENT_OF|IS_CHILD_OF|MARRIED_TO]-(b:Character) "
    "WHERE a.id <> $p AND b.id <> $p AND a.id <> b.id "
    "AND coalesce(a.is_dead, false) = false "
    "AND coalesce(b.is_dead, false) = false "
    "RETURN a.id, b.id ORDER BY a.id, b.id LIMIT 20",
    {"p": pid},
)
kin_pair = next(
    ((a, b) for a, b in kin_pairs if a not in sample_set and b not in sample_set),
    kin_pairs[0] if kin_pairs else (None, None),
)
ka, kb = kin_pair
check("(a) found a living NPC kin pair", bool(ka and kb))
if ka and kb:
    conn.execute(
        "MATCH (a:Character {id: $a})-[r:KNOWS_FACT]->(b:Character {id: $b}) "
        "DELETE r",
        {"a": ka, "b": kb},
    )
    nk.ensure_knows_name(conn, ka, kb, "household", 0)
    n_edges = rows(
        "MATCH (a:Character {id: $a})-[r:KNOWS_FACT]->(b:Character {id: $b}) "
        "WHERE r.via <> 'claimed' RETURN count(r)",
        {"a": ka, "b": kb},
    )[0][0]
    want_kin = set(fam.PLAIN_KEYS) | set(fam.CLOSE_KIN_KEYS)
    kk_kin = fam.known_keys_for(conn, ka, [kb]).get(kb, set())
    imp_kin = fam.implied_keys(conn, ka, kb)
    check(
        "(a) NPC kin pair -> tier 2 (single and batched)",
        fam.tier(conn, ka, kb) == 2
        and fam.tiers_for(conn, ka, [kb]).get(kb) == 2
        and fam.given(conn, ka, kb),
        f"tier={fam.tier(conn, ka, kb)} batched={fam.tiers_for(conn, ka, [kb])}",
    )
    check(
        "(a) NPC kin pair -> known_keys >= PLAIN + CLOSE_KIN with 0 KNOWS_FACT edges",
        n_edges == 0 and want_kin <= kk_kin and imp_kin == (want_kin - {"name"}),
        f"edges={n_edges} missing={sorted(want_kin - kk_kin)}",
    )
    check(
        "(a) knows_fact agrees on every PLAIN + CLOSE_KIN key and excludes EARNED_ONLY",
        all(fam.knows_fact(conn, ka, kb, k) for k in want_kin)
        and not (set(fam.EARNED_ONLY) & kk_kin),
        f"kk={sorted(kk_kin)}",
    )

# --- (b) NPC friends (IS_FRIEND) -> tier 2 with PLAIN -----------------------
npc_pool = [
    r[0] for r in rows(
        "MATCH (c:Character) WHERE c.id <> $p "
        "AND coalesce(c.is_dead, false) = false "
        "RETURN c.id ORDER BY c.id LIMIT 120",
        {"p": pid},
    )
    if r[0] not in sample_set and r[0] not in (ka, kb)
]
fa, fb = None, None
for i, cand_a in enumerate(npc_pool):
    for cand_b in npc_pool[i + 1:]:
        if not fam._is_kin(conn, cand_a, cand_b) and not fam._sworn_to(conn, cand_a, cand_b):
            fa, fb = cand_a, cand_b
            break
    if fa:
        break

check("(b) selected non-kin NPC pair for IS_FRIEND check", bool(fa and fb))
if fa and fb:
    conn.execute(
        "MATCH (a:Character {id: $a})-[r:KNOWS_FACT]->(b:Character {id: $b}) "
        "DELETE r",
        {"a": fa, "b": fb},
    )
    had_friend = bool(rows(
        "MATCH (a:Character {id: $a})-[r:IS_FRIEND]-(b:Character {id: $b}) "
        "RETURN r",
        {"a": fa, "b": fb},
    ))
    if not had_friend:
        conn.execute(
            "MATCH (a:Character {id: $a}), (b:Character {id: $b}) "
            "CREATE (a)-[:IS_FRIEND]->(b)",
            {"a": fa, "b": fb},
        )
    nk.ensure_knows_name(conn, fa, fb, "household", 0)
    kk_friend = fam.known_keys_for(conn, fa, [fb]).get(fb, set())
    imp_friend = fam.implied_keys(conn, fa, fb)
    want_plain = set(fam.PLAIN_KEYS)
    check(
        "(b) NPC friends (IS_FRIEND) -> tier 2 by given (single and batched)",
        fam.given(conn, fa, fb)
        and fam.tier(conn, fa, fb) == 2
        and fam.tiers_for(conn, fa, [fb]).get(fb) == 2,
        f"tier={fam.tier(conn, fa, fb)}",
    )
    check(
        "(b) NPC friends -> known_keys has PLAIN_KEYS and no CLOSE_KIN_KEYS",
        want_plain <= kk_friend
        and imp_friend == (want_plain - {"name"})
        and not (set(fam.CLOSE_KIN_KEYS) & kk_friend),
        f"kk={sorted(kk_friend)}",
    )
    if not had_friend:
        # Kuzu refuses an undirected DELETE: one per direction.
        for q in ("MATCH (a:Character {id: $a})-[r:IS_FRIEND]->(b:Character {id: $b}) DELETE r",
                  "MATCH (a:Character {id: $a})<-[r:IS_FRIEND]-(b:Character {id: $b}) DELETE r"):
            conn.execute(q, {"a": fa, "b": fb})

    # Also verify serves_cid (both directions) and storied vs un-storied IS_RIVAL.
    old_serves = rows(
        "MATCH (a:Character {id: $a}) RETURN coalesce(a.serves_cid, '')",
        {"a": fa},
    )[0][0]
    conn.execute(
        "MATCH (a:Character {id: $a}) SET a.serves_cid = $b",
        {"a": fa, "b": fb},
    )
    check(
        "(b) attendant<->master (serves_cid) is given tier 2 in both directions",
        fam.given(conn, fa, fb)
        and fam.given(conn, fb, fa)
        and fam.tier(conn, fa, fb) == 2
        and fam.tier(conn, fb, fa) == 2
        and fam.tiers_for(conn, fb, [fa]).get(fa) == 2,
    )
    conn.execute(
        "MATCH (a:Character {id: $a}) SET a.serves_cid = $s",
        {"a": fa, "s": old_serves or ""},
    )

# --- (c) Warmth bypass removed: opinion 90 / trust 70 -> tier 1 -------------
# Pick two NPCs in DIFFERENT structures with no bond, not kin, not sworn.
by_struct = {}
for sid, cid in rows(
    "MATCH (c:Character)-[:LOCATED_IN]->(s:LocationNode) "
    "WHERE c.id <> $p AND coalesce(c.is_dead, false) = false "
    "RETURN s.id, c.id ORDER BY s.id, c.id",
    {"p": pid},
):
    if cid not in sample_set and cid not in (ka, kb, fa, fb):
        by_struct.setdefault(sid, []).append(cid)

sids = sorted(by_struct)
wa, wb = None, None
for i, s1 in enumerate(sids):
    for s2 in sids[i + 1:]:
        for ca in by_struct[s1][:5]:
            for cb in by_struct[s2][:5]:
                if (not fam.given(conn, ca, cb)
                        and not fam.given(conn, cb, ca)
                        and fam.minutes_together(conn, ca, cb) == 0):
                    wa, wb = ca, cb
                    break
            if wa:
                break
        if wa:
            break
    if wa:
        break

check("(c) selected non-bonded, non-coworker NPC pair", bool(wa and wb))
if wa and wb:
    conn.execute(
        "MATCH (a:Character {id: $a})-[r:KNOWS_FACT]->(b:Character {id: $b}) "
        "DELETE r",
        {"a": wa, "b": wb},
    )
    for q in ("MATCH (a:Character {id: $a})-[r:SPOKE_WITH]->(b:Character {id: $b}) DELETE r",
              "MATCH (a:Character {id: $a})<-[r:SPOKE_WITH]-(b:Character {id: $b}) DELETE r"):
        conn.execute(q, {"a": wa, "b": wb})
    had_met_w = fam.has_met(conn, wa, wb)
    if not had_met_w:
        conn.execute(
            "MATCH (a:Character {id: $a}), (b:Character {id: $b}) "
            "CREATE (a)-[:HAS_MET]->(b), (b)-[:HAS_MET]->(a)",
            {"a": wa, "b": wb},
        )
    for tbl, sc in (("OPINION_OF", 90), ("TRUST_OF", 70)):
        if rows(f"MATCH (a:Character {{id: $a}})-[r:{tbl}]->(b:Character {{id: $b}}) "
                "RETURN r.score", {"a": wa, "b": wb}):
            conn.execute(
                f"MATCH (a:Character {{id: $a}})-[r:{tbl}]->(b:Character {{id: $b}}) "
                "SET r.score = $s",
                {"a": wa, "b": wb, "s": sc},
            )
        else:
            conn.execute(
                f"MATCH (a:Character {{id: $a}}), (b:Character {{id: $b}}) "
                f"CREATE (a)-[:{tbl} {{score: $s}}]->(b)",
                {"a": wa, "b": wb, "s": sc},
            )
    check(
        "(c) NPC pair with opinion 90 / trust 70 and no bond / not co-workers -> tier 1 (warmth bypass gone)",
        fam.tier(conn, wa, wb) == 1
        and fam.tiers_for(conn, wa, [wb]).get(wb) == 1
        and fam.implied_keys(conn, wa, wb) == {"trade", "home"},
        f"tier={fam.tier(conn, wa, wb)} batched={fam.tiers_for(conn, wa, [wb])}",
    )
    if not had_met_w:
        for q in ("MATCH (a:Character {id: $a})-[r:HAS_MET]->(b:Character {id: $b}) DELETE r",
                  "MATCH (a:Character {id: $a})<-[r:HAS_MET]-(b:Character {id: $b}) DELETE r"):
            conn.execute(q, {"a": wa, "b": wb})

# --- (d) seed_npc_circles: co-worker pair earns tier 2; idempotent ----------
seed1 = fam.seed_npc_circles(conn, now_min=0)

# Find a co-worker pair (same household, HAS_MET, not given by kin/sworn/bond).
home_members = {}
for q in (
    "MATCH (c:Character)-[:LOCATED_IN]->(s:LocationNode) "
    "WHERE coalesce(c.is_dead, false) = false "
    "AND (s.type = 'Structure' OR s.type = 'Fortification') "
    "RETURN s.id, c.id ORDER BY s.id, c.id",
    "MATCH (s:LocationNode)-[:CONTAINS]->(r:LocationNode)<-[:LOCATED_IN]-(c:Character) "
    "WHERE coalesce(c.is_dead, false) = false "
    "AND s.type = 'Structure' AND r.type = 'Room' "
    "RETURN s.id, c.id ORDER BY s.id, c.id",
):
    for sid, cid in rows(q):
        if cid != pid:
            home_members.setdefault(sid, []).append(cid)

cwa, cwb = None, None
for sid in sorted(home_members):
    mems = sorted(set(home_members[sid]))[:200]
    for i, a in enumerate(mems):
        for b in mems[i + 1:]:
            if fam.has_met(conn, a, b) and not fam.given(conn, a, b):
                cwa, cwb = a, b
                break
        if cwa:
            break
    if cwa:
        break

check("(d) found a non-given household co-worker pair", bool(cwa and cwb))
if cwa and cwb:
    cw_edges = [
        r[0] for r in rows(
            "MATCH (a:Character {id: $a})-[r:KNOWS_FACT]->(b:Character {id: $b}) "
            "WHERE r.via <> 'claimed' RETURN r.key ORDER BY r.key",
            {"a": cwa, "b": cwb},
        )
    ]
    cw_imp = fam.implied_keys(conn, cwa, cwb)
    cw_non_edge = cw_imp | ({"name"} if nk.knows_name(conn, cwa, cwb) else set())
    cw_fc = fam.fact_count(conn, cwa, cwb)
    cw_min = fam.minutes_together(conn, cwa, cwb)
    check(
        "(d) co-worker pair has 2 fact edges ('trait', 'faith') + 3 implied/name >= FACTS_FOR_INNER and >= 180 min -> tier 2",
        set(cw_edges) >= {"trait", "faith"}
        and len(cw_non_edge) == 3
        and cw_fc >= fam.FACTS_FOR_INNER
        and cw_min >= fam.MINUTES_FOR_INNER
        and fam.tier(conn, cwa, cwb) == 2
        and fam.tiers_for(conn, cwa, [cwb]).get(cwb) == 2,
        f"edges={cw_edges} non_edge={sorted(cw_non_edge)} fc={cw_fc} min={cw_min} tier={fam.tier(conn, cwa, cwb)}",
    )

kf_before_2 = rows("MATCH (:Character)-[r:KNOWS_FACT]->(:Character) RETURN count(r)")[0][0]
sw_before_2 = rows("MATCH (:Character)-[r:SPOKE_WITH]->(:Character) RETURN count(r), sum(r.minutes)")[0]
kn_before_2 = rows("MATCH (:Character)-[r:KNOWS_NAME]->(:Character) RETURN count(r)")[0][0]
seed2 = fam.seed_npc_circles(conn, now_min=0)
kf_after_2 = rows("MATCH (:Character)-[r:KNOWS_FACT]->(:Character) RETURN count(r)")[0][0]
sw_after_2 = rows("MATCH (:Character)-[r:SPOKE_WITH]->(:Character) RETURN count(r), sum(r.minutes)")[0]
kn_after_2 = rows("MATCH (:Character)-[r:KNOWS_NAME]->(:Character) RETURN count(r)")[0][0]
check(
    "(d) running seed_npc_circles twice writes nothing new",
    int(seed2) == 0
    and kf_before_2 == kf_after_2
    and sw_before_2 == sw_after_2
    and kn_before_2 == kn_after_2,
    f"seed2={seed2} kf={kf_before_2}->{kf_after_2} sw={sw_before_2}->{sw_after_2}",
)

# --- (f) ensure_station_names: commoner knows ruler's name via 'station' ----
# Pick a living commoner aged 5+ whose ruler (via lieges.ruler_of_subject) exists.
commoners = [
    r[0] for r in rows(
        "MATCH (c:Character) WHERE c.id <> $p "
        "AND coalesce(c.is_dead, false) = false "
        "AND coalesce(c.is_noble, false) = false "
        "RETURN c.id ORDER BY c.id LIMIT 200",
        {"p": pid},
    )
    if r[0] not in sample_set
]
cm_id, cm_ruler = None, None
for cid in commoners:
    r_id = lieges.ruler_of_subject(conn, cid)
    if r_id and r_id != pid:
        cm_id, cm_ruler = cid, r_id
        break
if not cm_id:
    for cid in commoners:
        r_id = lieges.ruler_of_subject(conn, cid)
        if r_id:
            cm_id, cm_ruler = cid, r_id
            break

check("(f) found a living commoner with a ruler from lieges.py", bool(cm_id and cm_ruler))
if cm_id and cm_ruler:
    # Clear any prior KNOWS_NAME on this pair so we verify ensure_station_names
    # writes via='station' cleanly.
    conn.execute(
        "MATCH (a:Character {id: $a})-[r:KNOWS_NAME]->(b:Character {id: $b}) "
        "DELETE r",
        {"a": cm_id, "b": cm_ruler},
    )

station1 = nk.ensure_station_names(conn, now_min=0)
if cm_id and cm_ruler:
    via_rows = rows(
        "MATCH (a:Character {id: $a})-[r:KNOWS_NAME]->(b:Character {id: $b}) "
        "RETURN r.via ORDER BY r.via",
        {"a": cm_id, "b": cm_ruler},
    )
    check(
        "(f) after ensure_station_names a commoner knows its ruler's name via 'station'",
        nk.knows_name(conn, cm_id, cm_ruler)
        and bool(via_rows)
        and via_rows[0][0] == "station",
        f"via={via_rows}",
    )
    cm_liege = lieges.liege_of(conn, cm_ruler)
    if cm_liege and cm_liege != cm_id:
        check(
            "(f) commoner also knows its ruler's liege's name",
            nk.knows_name(conn, cm_id, cm_liege),
        )

kn_before_st2 = rows("MATCH (:Character)-[r:KNOWS_NAME]->(:Character) RETURN count(r)")[0][0]
station2 = nk.ensure_station_names(conn, now_min=0)
kn_after_st2 = rows("MATCH (:Character)-[r:KNOWS_NAME]->(:Character) RETURN count(r)")[0][0]
check(
    "(f) a second run of ensure_station_names adds nothing",
    station2 == 0 and kn_before_st2 == kn_after_st2,
    f"station2={station2} {kn_before_st2}->{kn_after_st2}",
)

# Also verify station_names_for(conn, ruler_ids) for succession.
if cm_id and cm_ruler:
    conn.execute(
        "MATCH (a:Character {id: $a})-[r:KNOWS_NAME {via: 'station'}]->(b:Character {id: $b}) "
        "DELETE r",
        {"a": cm_id, "b": cm_ruler},
    )
    re_seeded = nk.station_names_for(conn, [cm_ruler], now_min=0)
    check(
        "(f) station_names_for re-seeds subjects of the given ruler and is idempotent",
        re_seeded >= 1
        and nk.knows_name(conn, cm_id, cm_ruler)
        and nk.station_names_for(conn, [cm_ruler], now_min=0) == 0,
        f"re_seeded={re_seeded}",
    )

# --- (e) PLAYER's tier and learned_facts toward 10 sampled souls unchanged --
player_after = {
    c: (
        fam.tier(conn, pid, c),
        fam.learned_facts(conn, pid, c),
        fam.known_keys_for(conn, pid, [c]).get(c, set()),
        fam.fact_rows(conn, pid, c),
    )
    for c in sample_10
}
player_tiers_after = fam.tiers_for(conn, pid, sample_10)
check(
    "(e) player tier, learned_facts, known_keys_for and fact_rows toward 10 sampled souls are identical before and after both seeds",
    len(sample_10) == 10
    and player_before == player_after
    and player_tiers_before == player_tiers_after
    and fam.implied_keys(conn, pid, sample_10[0]) == set(),
    f"diffs={[c for c in sample_10 if player_before[c] != player_after[c]]}",
)

# --- (g) Scale: edge counts written by both seeds printed -------------------
print(
    f"[scale] seed_npc_circles: pairs={seed1['pairs']}, "
    f"spoke_written={seed1['spoke']}, facts_written={seed1['facts']}, "
    f"names_written={seed1['names']}; "
    f"ensure_station_names: names_written={station1}"
)
check(
    "(g) edge counts written by both seeds are printed and positive on a fresh run",
    seed1["pairs"] > 0 and (seed1["facts"] > 0 or kf_before_2 > 0) and kn_after_st2 > 0,
    f"seed1={dict(seed1)} station1={station1}",
)

conn.close()
db.close()

print(f"\n{len(PASSED)} passed, {len(FAILED)} failed")
sys.exit(1 if FAILED else 0)
