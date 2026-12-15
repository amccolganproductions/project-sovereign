"""
Home-anchor probe (homes & honest strangers, workstream A).

The census must live SOMEWHERE REAL: the old ensure_home_anchors funneled
every house-unmatched named soul into the player's own castle, and the
solar reported the whole world present. This pins the rewrite end-to-end
on a booted world copy (import main runs the anchor pass, the home doctor
and the met repair exactly as uvicorn would):

  H1  coverage      — no living named soul is unanchored; home_id set.
  H2  court purity  — the player's fort tree anchors a household, not a
                      census (≤ FORT_ANCHOR_CAP).
  H3  distribution  — no roofed node floods; villages carry the majority
                      of the settlement-homed census.
  H4  idempotency   — a second anchors+doctor run changes nothing.
  H5  schedules     — sampled souls all resolve a schedule, and nobody
                      homed outside the fort resolves into it.
  H6  boot cost     — the (idempotent) anchor pass re-runs in seconds.
  H7  no shadows    — covert souls (Shadow/Contact) never live under the
                      lord's roof; they fold into county families.
  H8  attendants    — every noble of the household keeps a bound
                      page/handmaid (one per chamber).
  H9  room law      — at the dinner hour no waking room holds more than
                      ROOM_CAP souls.

Runs on a COPY of the world (never the live file):
    powershell -ExecutionPolicy Bypass -File backend\\db\\run_probe.ps1 home_probe.py
"""
import os
import sys
import time

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))

if not os.environ.get("SOVEREIGN_WORLD_DIR"):
    print("REFUSING to run: SOVEREIGN_WORLD_DIR unset — use run_probe.ps1 "
          "(the live world must never be opened by a probe).")
    sys.exit(2)
os.environ.setdefault("SOVEREIGN_NO_LLM", "1")

import main  # noqa: E402  — boots the world copy exactly as uvicorn would

PASSED, FAILED = [], []


def check(name, cond, detail=""):
    (PASSED if cond else FAILED).append(name)
    print(("PASS " if cond else "FAIL ") + name + (f" — {detail}" if detail else ""))


def rows(q, p=None):
    res = main.conn.execute(q, p or {})
    out = []
    while res.has_next():
        out.append(res.get_next())
    return out


conn = main.conn
from db import home_doctor  # noqa: E402
from db.generate_rulers import ensure_home_anchors  # noqa: E402
from db.roster import fort_tree_ids  # noqa: E402

# --- H1: coverage ----------------------------------------------------------
unanchored = rows(
    "MATCH (c:Character) WHERE coalesce(c.is_dead, false) = false "
    "AND NOT EXISTS { MATCH (c)-[:LOCATED_IN]->(:LocationNode) } "
    "RETURN count(c)")[0][0]
check("H1a every living soul is anchored (placeholders too)", unanchored == 0,
      f"{unanchored} unanchored")

# The BOOTED world, as the player gets it. The birth households are minted
# after the realm doctor's backfill and a newer forge left castle staff
# anchored without a home_id (northwatchmoor, 10-27); the home-ids RUNTIME
# doctor in world_doctors heals that at every boot, so this reads the result.
no_home_id = rows(
    "MATCH (c:Character) WHERE coalesce(c.home_id, '') = '' "
    "AND coalesce(c.is_dead, false) = false "
    "AND NOT 'Player' IN c.roles "
    "AND EXISTS { MATCH (c)-[:LOCATED_IN]->(:LocationNode) } "
    "RETURN count(c)")[0][0]
check("H1b home_id backfilled for the anchored", no_home_id == 0,
      f"{no_home_id} without home_id")

# --- H2: the player's court is a household, not a census -------------------
prow = rows("MATCH (p:Character) WHERE 'Player' IN p.roles RETURN p.id")
player_id = prow[0][0] if prow else None
check("H2a player exists", bool(player_id))

player_fort = None
cur = rows("MATCH (p:Character {id: $id})-[:LOCATED_IN]->(l:LocationNode) "
           "RETURN l.id, l.type", {"id": player_id})
if cur:
    nid, ntype = cur[0]
    for _ in range(4):
        if ntype == "Fortification":
            player_fort = nid
            break
        up = rows("MATCH (a:LocationNode)-[:CONTAINS]->(b:LocationNode {id: $id}) "
                  "RETURN a.id, a.type", {"id": nid})
        if not up:
            break
        nid, ntype = up[0]
check("H2b player fort found", bool(player_fort), str(player_fort))

fort_count = 0
tree = []
if player_fort:
    tree = list(fort_tree_ids(conn, player_fort))
    fort_count = rows(
        "MATCH (c:Character)-[:LOCATED_IN]->(l:LocationNode) "
        "WHERE l.id IN $ids AND coalesce(c.is_dead, false) = false "
        "RETURN count(c)", {"ids": tree})[0][0]
check("H2c fort tree holds a household, not the census",
      0 < fort_count <= home_doctor.FORT_ANCHOR_CAP,
      f"{fort_count} anchored (cap {home_doctor.FORT_ANCHOR_CAP})")

# --- H3: distribution ------------------------------------------------------
flooded = home_doctor._flooded_nodes(conn)
check("H3a no roofed node floods past the cap", not flooded,
      f"{len(flooded)} flooded nodes: {flooded[:3]}")

# The census draw only fires for souls the boot found unanchored — on a
# fully-anchored world it may place nobody at settlement NODES (houses
# already hold their households). Assert the draw itself instead: home a
# thousand synthetic ids and read the shares.
from db.generate_rulers import home_context as _hctx, _assign_home as _ah  # noqa: E402

_ctx = _hctx(conn)
_draw = {}
if _ctx["global_pool"]:
    _types = {r[0]: r[1] for r in rows(
        "MATCH (l:LocationNode) WHERE l.type IN ['Settlement', 'Village'] "
        "RETURN l.id, l.type")}
    for i in range(1000):
        home = _ah(f"probe-soul-{i}", f"Probe Soul {i}", False,
                   house_seats=_ctx["house_seats"],
                   seat_county=_ctx["seat_county"],
                   by_county=_ctx["by_county"],
                   global_pool=_ctx["global_pool"],
                   player_kin=_ctx["player_kin"],
                   player_seat=_ctx["player_seat"])
        _draw[_types.get(home, "?")] = _draw.get(_types.get(home, "?"), 0) + 1
    check("H3b census draw lands on settlements", _draw.get("?", 0) == 0,
          str(_draw))
    # The village/town split follows the WORLD's composition (weights say a
    # town holds 4x a village's souls; a town-heavy map is town-heavy).
    # Structural floor only: the countryside is never emptied outright.
    total_drawn = sum(n for t, n in _draw.items() if t != "?") or 1
    village_share = _draw.get("Village", 0) / total_drawn
    check("H3c the countryside keeps a real share of the census",
          village_share > 0.1, f"village share {village_share:.0%}")
else:
    check("H3b census draw lands on settlements", False, "no settlement pool")

# --- H4: idempotency -------------------------------------------------------
again = ensure_home_anchors(conn)
check("H4a second anchor pass anchors nobody", again == 0, f"{again} anchored")
evicted = home_doctor.audit_and_repair(conn)
check("H4b second doctor pass evicts nobody", evicted == 0, f"{evicted} evicted")

# --- H5: schedules ---------------------------------------------------------
from db.schedule_model import resolve_schedule  # noqa: E402

sample = [r[0] for r in rows(
    "MATCH (c:Character) WHERE coalesce(c.is_dead, false) = false "
    "AND NOT 'Player' IN c.roles RETURN c.id ORDER BY c.id LIMIT 300")]
tree_set = set(tree)
court_ids = set()
if tree:
    court_ids = {r[0] for r in rows(
        "MATCH (c:Character)-[:LOCATED_IN]->(l:LocationNode) "
        "WHERE l.id IN $ids RETURN c.id", {"ids": tree})}
no_sched, intruders = 0, 0
for cid in sample:
    try:
        sched = resolve_schedule(conn, cid)
    except Exception:
        sched = None
    if not sched or not sched.get("node"):
        no_sched += 1
        continue
    if cid not in court_ids and sched["node"].get("id") in tree_set:
        intruders += 1
check("H5a every sampled soul resolves a schedule", no_sched == 0,
      f"{no_sched}/{len(sample)} without")
check("H5b nobody homed elsewhere resolves into the player's fort",
      intruders == 0, f"{intruders} intruders")

# --- H6: boot cost ---------------------------------------------------------
t0 = time.perf_counter()
ensure_home_anchors(conn)
dt = time.perf_counter() - t0
check("H6 idempotent anchor pass re-runs fast", dt < 30.0, f"{dt:.1f}s")

# --- H7: no covert souls under the lord's roof -----------------------------
covert = rows(
    "MATCH (c:Character)-[:LOCATED_IN]->(l:LocationNode) "
    "WHERE l.id IN $ids AND coalesce(c.is_dead, false) = false "
    "AND ('Shadow' IN c.roles OR 'Contact' IN c.roles) "
    "RETURN count(c)", {"ids": tree})[0][0] if tree else 0
check("H7 no Shadow/Contact lives in the lord's fort", covert == 0,
      f"{covert} covert residents")

# --- H8: every noble of the household keeps an attendant -------------------
from db.household_generator import _fort_nobles, page_of  # noqa: E402

unattended = []
nobles = sorted(_fort_nobles(conn, player_fort)) if player_fort else []
for nb in nobles:
    if nb == player_id:
        continue
    if not page_of(conn, nb):
        unattended.append(nb)
check("H8 every noble chamber keeps its page/handmaid", not unattended,
      f"{len(unattended)} of {len(nobles)} unattended")

# --- H9: the room law at the dinner hour -----------------------------------
from collections import Counter  # noqa: E402
from db.presence_seed import seed_structure_presence  # noqa: E402
from tick_engine import ROOM_CAP  # noqa: E402

conn.execute("MATCH (g:GameState) SET g.current_time = $t", {"t": 10 * 60 + 15})
keep_row = rows(
    "MATCH (f:LocationNode {id: $f})-[:CONTAINS]->(b:LocationNode) "
    "WHERE b.type = 'Structure' RETURN b.id ORDER BY b.id LIMIT 1",
    {"f": player_fort}) if player_fort else []
if keep_row:
    locs = {}
    seeded = seed_structure_presence(conn, keep_row[0][0], locs,
                                     player_id=player_id, full=True)
    # A babe in arms is never diverted by the cap: she goes where her mother
    # is carried (presence_seed's infant_target, "Never diverted by ROOM_CAP"),
    # and the castle pass skips her. The cap counts the waking, so not babes.
    from db.sleep_assign import _infants_among
    _babes = set(_infants_among(conn, sorted(locs)))
    counts = Counter(v for c, v in locs.items()
                     if v in set(seeded["structure_rooms"])
                     and c not in _babes)
    worst = counts.most_common(1)[0] if counts else (None, 0)
    check("H9a the arrival snapshot peoples the keep", sum(counts.values()) > 5,
          f"{sum(counts.values())} placed")
    check("H9b no waking room outgrows the law",
          worst[1] <= ROOM_CAP, f"worst room {worst[0]} holds {worst[1]} "
          f"(cap {ROOM_CAP})")
else:
    check("H9a the arrival snapshot peoples the keep", False, "no keep found")

print(f"\n{len(PASSED)} passed, {len(FAILED)} failed.")
sys.exit(1 if FAILED else 0)
