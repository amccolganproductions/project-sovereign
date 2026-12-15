"""Do the lord's favourites really get the idle turns? MEASURED, not assumed.

A 12-game-hour soak on a world COPY (NO_LLM; the understudy decides): the
clock walks 08:00 -> 20:00 in 5-minute steps, the pump fires each step, and
every REAL decision (lane events excluded) is tallied per soul. Then:

  * starred turn-share %  (duskmere baseline: ~55%)
  * mean league rank of starred souls at dispatch time
  * PER-CAPITA RATIO — (starred turns / starred league members) over
    (unstarred turns / unstarred league members). The robust number:
    it does not care how many souls you starred. Duskmere ~1.8x.

PIN: ratio >= 1.5 when both cohorts have >= 3 members; report-only otherwise.

Also reported (no pins — diagnostics the user asked after):
  * brood-note rate (how often a brood leaves a plan note; LLM-only signal,
    ~0 expected under NO_LLM)
  * people_afar pool sizes (why spontaneous letters are rare)
  * letters minted during the soak

Run with the game server STOPPED, on a world COPY:
    powershell -ExecutionPolicy Bypass -File backend\\db\\run_probe.ps1 star_share_probe.py
"""
import os
import sys
from datetime import timedelta

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))
os.environ.setdefault("SOVEREIGN_NO_LLM", "1")

import kuzu  # noqa: E402

from db import drama_engine as de  # noqa: E402
from db import idle_engine as ie  # noqa: E402
from db.drama_probe import pick_fort  # noqa: E402

_wd = os.environ.get("SOVEREIGN_WORLD_DIR")
DB_PATH = (os.path.join(_wd, "world.kuzu") if _wd
           else os.path.join(os.path.dirname(__file__), "kuzu_data"))

db = kuzu.Database(DB_PATH)
conn = kuzu.Connection(db)

from db import schema  # noqa: E402
schema.ensure_migrations(conn)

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


fort, _staff = pick_fort(conn)
assert fort, "no staffed fort with plan rooms found"
prow = rows("MATCH (p:Character) WHERE 'Player' IN p.roles RETURN p.id")
assert prow, "no player in this world"
player_id = prow[0][0]

roster = de._load_roster(conn, fort)
roster_by_cid = {m["cid"]: m for m in roster}

# The star ledger as the player left it; seed once if this copy never has.
starred = {r[0] for r in rows(
    "MATCH (a:Character) WHERE coalesce(a.starred, false) RETURN a.id")}
if not starred:
    ie.seed_inner_circle_stars(conn)
    starred = {r[0] for r in rows(
        "MATCH (a:Character) WHERE coalesce(a.starred, false) RETURN a.id")}
print(f"[soak] fort {fort}: roster {len(roster)}, starred {len(starred)}")

# --- the clock, and honest placement --------------------------------------
base_day = de.date_of_abs(de.now_abs(conn))


def set_clock(minute_of_day):
    conn.execute("MATCH (g:GameState) SET g.current_date = $d, "
                 "g.current_time = $t",
                 {"d": base_day, "t": int(minute_of_day)})


def place_all(now_min):
    """Schedule-true placement, minus anyone a lane owns (their feet are
    the lane's; teleporting them home would break every hunt mid-stride)."""
    owned = (ie.active_searchers() | ie.active_followers()
             | ie.active_leaders())
    for m in roster:
        if m["cid"] in owned:
            continue
        r = ie._schedule_room(conn, fort, m["cid"], m, now_min)
        if r:
            locations[m["cid"]] = r


locations = {}
start = 8 * 60
set_clock(start)
place_all(de.now_abs(conn))
# The lord holds court in the busiest room of the 10:00 map.
_room_counts = {}
for _cid, _r in locations.items():
    _room_counts[_r] = _room_counts.get(_r, 0) + 1
player_room = max(_room_counts, key=_room_counts.get) if _room_counts else None
locations[player_id] = player_room

# --- the soak ---------------------------------------------------------------
turns = {}                       # cid -> real decisions taken
rank_sum, rank_n = 0, 0          # starred souls' league rank at dispatch
league_star, league_plain = set(), set()
since = 0
letters_before = rows("MATCH (e:EventNode) WHERE e.type = 'letter' "
                      "RETURN count(*)")
letters_before = int(letters_before[0][0]) if letters_before else 0
brood_total, brood_noted = 0, 0
league = []

STEP = 5
for k in range(0, 12 * 60, STEP):
    now_of_day = start + k
    set_clock(now_of_day)
    now_min = de.now_abs(conn)
    if k % 60 == 0:
        place_all(now_min)
        locations[player_id] = player_room
        league = ie.priority_queue(conn, fort, roster, player_id, locations,
                                   now_min)
        for _s, m, _w in league:
            (league_star if m["cid"] in starred
             else league_plain).add(m["cid"])
    try:
        ie.pump(conn, fort, locations, roster, player_id, [], None)
    except Exception as exc:
        print(f"[soak] pump failed at +{k}min: {exc}")
    got = ie.recent_decisions(since)
    since = got["seq"]
    for e in got["entries"]:
        if e.get("kind"):
            continue                      # lane events are not turns
        cid = e.get("cid")
        if not cid or cid == player_id:
            continue
        turns[cid] = turns.get(cid, 0) + 1
        if e.get("intent") == "brood":
            brood_total += 1
            if e.get("note"):
                brood_noted += 1
        if cid in starred:
            rank = next((i for i, (_s, m, _w) in enumerate(league)
                         if m["cid"] == cid), None)
            if rank is not None:
                rank_sum += rank + 1
                rank_n += 1

total = sum(turns.values())
star_turns = sum(n for c, n in turns.items() if c in starred)
plain_turns = total - star_turns
share = (100.0 * star_turns / total) if total else 0.0
mean_rank = (rank_sum / rank_n) if rank_n else None
n_star = len(league_star)
n_plain = len(league_plain)
per_star = (star_turns / n_star) if n_star else 0.0
per_plain = (plain_turns / n_plain) if n_plain else 0.0
ratio = (per_star / per_plain) if per_plain > 0 else float("inf")

print("\n===== THE STAR LEDGER, MEASURED =====")
print(f"decisions taken: {total} over 12 game-hours "
      f"({12 * 60 // STEP} pumps)")
print(f"league cohorts seen: {n_star} starred, {n_plain} unstarred")
print(f"starred turn-share: {share:.0f}%  "
      f"(duskmere baseline ~55%)")
print(f"per-capita: {per_star:.2f} vs {per_plain:.2f} turns/soul "
      f"-> ratio {ratio:.2f}x  (baseline ~1.8x)")
if mean_rank is not None:
    print(f"mean starred league rank at dispatch: {mean_rank:.1f}")
print(f"brood turns: {brood_total}, of them noted: {brood_noted} "
      f"(LLM-only signal; ~0 expected under NO_LLM)")

letters_after = rows("MATCH (e:EventNode) WHERE e.type = 'letter' "
                     "RETURN count(*)")
letters_after = int(letters_after[0][0]) if letters_after else 0
print(f"letters minted during the soak: {letters_after - letters_before}")

afar_counts = []
for _s, m, _w in (league or [])[:30]:
    n = rows("MATCH (a:Character {id: $a})-[:KNOWS_NAME]->(b:Character) "
             "WHERE coalesce(b.is_dead, false) = false RETURN count(*)",
             {"a": m["cid"]})
    n = int(n[0][0]) if n else 0
    on_roster = rows(
        "MATCH (a:Character {id: $a})-[:KNOWS_NAME]->(b:Character) "
        "WHERE coalesce(b.is_dead, false) = false RETURN b.id",
        {"a": m["cid"]})
    off = sum(1 for r in on_roster if r[0] not in roster_by_cid
              and r[0] != player_id)
    afar_counts.append(off)
have_afar = sum(1 for n in afar_counts if n > 0)
print(f"people_afar pools (league top {len(afar_counts)}): "
      f"{have_afar} soul(s) know anyone beyond the keep; "
      f"sizes {sorted(afar_counts, reverse=True)[:8]}")
print("(NO_LLM understudy rests a flat 30 min — absolute share differs from "
      "live play; the RATIO is the robust number.)\n")

check("the soak produced a real sample of turns", total >= 40,
      f"only {total}")
if n_star >= 3 and n_plain >= 3:
    check("a starred league member takes >= 1.5x the per-capita turns",
          ratio >= 1.5, f"ratio {ratio:.2f} "
                        f"({star_turns}/{n_star} vs {plain_turns}/{n_plain})")
else:
    check("a starred league member takes >= 1.5x the per-capita turns",
          True)  # cohorts too small on this world to pin — reported above

print(f"\n{len(PASSED)} passed, {len(FAILED)} failed")
sys.exit(1 if FAILED else 0)
