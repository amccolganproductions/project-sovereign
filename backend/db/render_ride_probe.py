"""render_ride_probe.py - headless probe for Living Towns P3: THE RENDER RIDE (db/render_ride.py).

Run via the probe runner (hands this probe a pristine world copy):
    backend\\.venv\\Scripts\\python.exe backend\\db\\run_probes.py --probe render_ride_probe

Checks:
  RR1  plan returns None for a non-player title and for a county that is not the player's seat
       county; returns a dict with one entry per Settlement/Village of the seat county for the
       player's own title, exactly one principal, every w > 0.
  RR2  resolve sums: for carried amounts (0, 1, 7, 1000, 12345), delivered_d + robbed_d + skim_d
       == carried_d, every town's share_d == delivered + robbed + skim, sum of share_d == carried_d,
       nothing negative; reload determinism (equal inputs -> equal outputs) and three consecutive
       months each summing cleanly.
  RR3  forced robbery: with finance_engine.h01 patched ("render_rob|" -> 0.0, "render_take|" -> 0.5)
       and banditry 60, every headed town is robbed of between half and all of its share; a town
       with an outlaw gets a purse statement for that outlaw with its robbed_d, a town with none
       adds its robbed_d to to_folk_d; sum(statement pence) + to_folk_d == robbed_d + skim_d.
  RR4  no robbery when banditry is 0 (p is 0) whatever the dice.
  RR5  the skim: with corruption 50, a plan in which exactly ONE head is marked honest: False gives
       a skim to that head only, <= 60% of what he carries after robbery, with a purse statement
       paying him; a plan with every head honest gives skim_d == 0.
  RR6  resolve writes state["render_rides"] (mkey, county, day, towns) and
       state["town_reports"][sid] = {day, by, mkey, render_d, robbed_d, said_due_d, prev_render_d};
       said_due_d == share_d - skim_d; a second month's resolve carries the first month's render_d
       as prev_render_d; resolving the SAME month twice does not shift prev_render_d.
  RR7  finance_sweep.drain(..., ride=True) returns banditry_mult == 1.0 and graft_mult == 1.0 on a
       blob with banditry 60 and corruption 50, while ride=False on the same blob gives both < 1.0.
  RR8  conservation: the world's coin (titles + souls + tills + folk + church) after the month
       equals before plus the month's known mints and less its known burns, and for the player's
       riding title render_of[tid]["coin"] == due_d + mine_d - short_d - ride robbed_d - ride skim_d.
  RR9  the player's seat-county title has a ride in render_of with towns; an NPC lord's Count title
       has ride None and (with banditry > 0) a drain banditry_mult < 1.0.
  RR10 with a robbery forced for the month run and one living outlaw present: that outlaw's
       Character.gold rose by the sum of robbed_d of the towns that named him; a theft deed exists
       with ref_id "render_<sid>_<mkey>"; state["robbed"][county] rose.
  RR11 with one head forced dishonest for the month run (finance_audit.honest_of patched) on a
       county with corruption > 0: his Character.gold rose by his skim_d and an embezzlement deed
       by him exists with ref_id "settlement_<sid>".
  RR12 render_ride.ledger_lines gives one "was robbed on the road" line per robbed town; with
       council_intel.steward_gate patched to None there is no "keeps back" / "seem thin" line;
       patched to tier "low" there is "The reeves' accounts seem thin"; tier "high" (dishonest
       False) names each skimming head with his exact sum.
  RR13 reeve_lines(conn, head_cid) returns 1 or 2 lines for a head in the month's ride, the second
       only if he was robbed, and [] for a soul who heads nothing.
  RR14 fallback: with render_ride.resolve patched to raise, the month still runs and the player's
       title gets coin == mine_d + paid_d with ride None.
"""
import copy
import datetime
import json
import os
import shutil
import sys
import tempfile

_HERE = os.path.dirname(os.path.abspath(__file__))
_BACKEND = os.path.dirname(_HERE)
if _BACKEND not in sys.path:
    sys.path.insert(0, _BACKEND)

if not os.environ.get("SOVEREIGN_WORLD_DIR") \
        and not os.environ.get("SOVEREIGN_PROBE_SRC_DB"):
    print("REFUSING to run: SOVEREIGN_WORLD_DIR unset - use run_probes.py "
          "(the live world must never be opened by a probe).")
    sys.exit(2)
os.environ.setdefault("SOVEREIGN_NO_LLM", "1")

from db import council_intel as ci  # noqa: E402
from db import econ  # noqa: E402
from db import finance_audit as aud  # noqa: E402
from db import finance_engine as fe  # noqa: E402
from db import finance_model as fm  # noqa: E402
from db import finance_sweep as fsw  # noqa: E402
from db import null_insert_probe  # noqa: E402
from db import probe_harness as ph  # noqa: E402
from db import purse  # noqa: E402
from db import reeves  # noqa: E402
from db import render_ride as rr  # noqa: E402
from db import soul_spend as ss  # noqa: E402
from db import world_doctors as wd  # noqa: E402
from db.placeholder_generator import generate_dob, insert_placeholder_char  # noqa: E402

PASSED, FAILED = [], []


def check(label, ok, detail=""):
    (PASSED if ok else FAILED).append(label)
    print(("  ok    " if ok else "  FAIL  ") + label
          + (f"  ({detail})" if detail and not ok else ""))


def _one(conn, q, p=None):
    r = ph.rows(conn, q, p)
    return r[0] if r else None


def _get_blob(conn, loc_id):
    row = _one(conn, "MATCH (l:LocationNode {id: $id}) RETURN l.blob", {"id": loc_id})
    try:
        return json.loads((row[0] if row else "") or "{}") or {}
    except Exception:
        return {}


def _set_blob(conn, loc_id, blob):
    conn.execute("MATCH (l:LocationNode {id: $id}) SET l.blob = $b",
                 {"id": loc_id, "b": json.dumps(blob)})


def _cgold(conn, cid):
    # (cases C2b-2: the month's end banks a soul's savings in his strongbox: his coin is purse + box)
    return purse.total_wealth(conn, cid)


def _set_cgold(conn, cid, pence):
    conn.execute("MATCH (c:Character {id: $c}) SET c.gold = $g",
                 {"c": cid, "g": int(pence)})


def _tills(conn):
    n = 0
    for (b,) in ph.rows(conn, 'MATCH (l:LocationNode) WHERE l.blob CONTAINS \'"till"\' RETURN l.blob'):
        try:
            n += int(((json.loads(b) or {}).get("shop") or {}).get("till") or 0)
        except Exception:
            pass
    return n


def _boxes(conn):
    from db import strongbox
    return sum(purse.balance(conn, (purse.BOX, c_)) for c_ in strongbox.box_owners(conn))


def _world_coin(conn, est):
    """Every coin there is: souls + strongboxes + titles + tills + the folk and church purses."""
    return (int(_one(conn, "MATCH (c:Character) RETURN sum(coalesce(c.gold, 0))")[0]) + _boxes(conn)
            + int(_one(conn, "MATCH (t:TitleNode) RETURN sum(coalesce(t.gold, 0))")[0])
            + _tills(conn)
            + sum(int(c.get("folk_d") or 0) + int(c.get("church_d") or 0)
                  for c in (est.get("counties") or {}).values()))


def _next_month(dd):
    return datetime.date(dd.year + (1 if dd.month == 12 else 0),
                         1 if dd.month == 12 else dd.month + 1, 1)


def _ensure_cast(conn):
    """Find or mint the player's seat-county Count title, its Settlements/Villages and their
    living heads, and an NPC lord's Count title in another county."""
    fe.ensure_schema(conn)
    fe.ensure_money_scale(conn)
    if not econ.load(conn).get("counties"):
        wd._mig_econ_seed(conn)
    reeves.ensure_reeves(conn)

    prow = _one(conn, "MATCH (p:Character) WHERE 'Player' IN p.roles RETURN p.id ORDER BY p.id")
    if not prow:
        return None
    pid = prow[0]

    seat_c = rr.seat_county(conn, pid)
    titles, lieges, demesne = fe._bulk_world(conn)

    ptid = next((tid for tid, t in sorted(titles.items())
                 if t.get("is_player") and t.get("tier") == "Count"
                 and (demesne.get(tid) or {}).get("county") == seat_c), None)
    if not ptid:
        # Mint/wire the seat-county Count title to the player on this probe's world copy.
        cand_tid = next((tid for tid, d in sorted(demesne.items())
                         if d.get("county") == seat_c and (d.get("Settlement", 0) + d.get("Village", 0)) > 0),
                        None)
        if not cand_tid:
            cand_tid = next((tid for tid, d in sorted(demesne.items())
                             if d.get("county") and (d.get("Settlement", 0) + d.get("Village", 0)) > 0),
                            None)
        if not cand_tid:
            return None
        conn.execute("MATCH (:Character)-[r:HOLDS_TITLE]->(t:TitleNode {id: $t}) DELETE r",
                     {"t": cand_tid})
        conn.execute("MATCH (p:Character {id: $p}), (t:TitleNode {id: $t}) CREATE (p)-[:HOLDS_TITLE]->(t)",
                     {"p": pid, "t": cand_tid})
        conn.__dict__.clear()
        fe.ensure_schema(conn)
        seat_c = rr.seat_county(conn, pid)
        titles, lieges, demesne = fe._bulk_world(conn)
        ptid = cand_tid

    ntid = next((tid for tid, t in sorted(titles.items())
                 if not t.get("is_player") and t.get("holder") and t.get("tier") == "Count"
                 and tid in demesne and demesne[tid].get("county")
                 and demesne[tid]["county"] != seat_c), None)
    if not ntid:
        return None

    places = ph.rows(
        conn,
        "MATCH (co:LocationNode {id: $id})-[:CONTAINS]->(s:LocationNode) "
        "WHERE s.type = 'Settlement' OR s.type = 'Village' "
        "RETURN s.id, s.name, s.type ORDER BY s.id",
        {"id": seat_c},
    )
    if len(places) < 2:
        # Ensure at least two places in the seat county so single-crooked vs honest-peer checks hold.
        spare = _one(
            conn,
            "MATCH (other:LocationNode {type: 'County'})-[:CONTAINS]->(v:LocationNode {type: 'Village'}) "
            "WHERE other.id <> $c RETURN other.id, v.id ORDER BY v.id LIMIT 1",
            {"c": seat_c},
        )
        if spare:
            conn.execute(
                "MATCH (other:LocationNode {id: $o})-[r:CONTAINS]->(v:LocationNode {id: $v}) DELETE r",
                {"o": spare[0], "v": spare[1]},
            )
            conn.execute(
                "MATCH (co:LocationNode {id: $c}), (v:LocationNode {id: $v}) CREATE (co)-[:CONTAINS]->(v)",
                {"c": seat_c, "v": spare[1]},
            )
            reeves.ensure_reeves(conn)
            titles, lieges, demesne = fe._bulk_world(conn)
            places = ph.rows(
                conn,
                "MATCH (co:LocationNode {id: $id})-[:CONTAINS]->(s:LocationNode) "
                "WHERE s.type = 'Settlement' OR s.type = 'Village' "
                "RETURN s.id, s.name, s.type ORDER BY s.id",
                {"id": seat_c},
            )

    return {
        "pid": pid,
        "seat_c": seat_c,
        "ptid": ptid,
        "ptitle": titles[ptid],
        "pdrow": demesne[ptid],
        "ntid": ntid,
        "ntitle": titles[ntid],
        "ndrow": demesne[ntid],
        "npc_c": demesne[ntid]["county"],
        "places": places,
    }


def run_probe(conn):
    cast = _ensure_cast(conn)
    if not cast:
        print("SKIP: world lacks a Count title with settlements/villages")
        return

    pid = cast["pid"]
    seat_c = cast["seat_c"]
    ptid = cast["ptid"]
    ptitle = cast["ptitle"]
    pdrow = cast["pdrow"]
    ntid = cast["ntid"]
    ntitle = cast["ntitle"]
    ndrow = cast["ndrow"]
    npc_c = cast["npc_c"]
    places = cast["places"]
    place_sids = [r[0] for r in places]

    mkey0 = "1066-04"
    d_ord0 = datetime.date(1066, 4, 1).toordinal()

    # ------------------------------------------------------------------
    # RR1. plan() contract
    # ------------------------------------------------------------------
    print("\nRR1. render_ride.plan contract")
    pl_npc_own = rr.plan(conn, ntitle, npc_c, ndrow, mkey0)
    pl_npc_seat = rr.plan(conn, ntitle, seat_c, pdrow, mkey0)
    pl_non_player_copy = rr.plan(conn, dict(ptitle, is_player=False), seat_c, pdrow, mkey0)
    pl_wrong_county = rr.plan(conn, ptitle, npc_c, ndrow, mkey0)
    pl = rr.plan(conn, ptitle, seat_c, pdrow, mkey0)

    principal_ok = (
        isinstance(pl, dict)
        and isinstance(pl.get("principal"), int)
        and 0 <= pl["principal"] < len(pl.get("towns") or [])
        and sum(1 for t in pl["towns"] if float(t.get("w", 0)) >= fm.RENDER_COUNTY_BASE_M) == 1
        and float(pl["towns"][pl["principal"]].get("w", 0)) >= fm.RENDER_COUNTY_BASE_M
    )
    check(
        "RR1 plan returns None for non-player title and non-seat county; returns seat-county "
        "dict with one entry per Settlement/Village, one principal, every w > 0",
        pl_npc_own is None
        and pl_npc_seat is None
        and pl_non_player_copy is None
        and pl_wrong_county is None
        and isinstance(pl, dict)
        and pl.get("county") == seat_c
        and pl.get("lord") == pid
        and [t["sid"] for t in pl.get("towns") or []] == place_sids
        and principal_ok
        and all(float(t.get("w", 0)) > 0 and bool(t.get("head")) for t in pl["towns"]),
        f"npc={pl_npc_own} wrong_county={pl_wrong_county} pl={pl}",
    )
    if not isinstance(pl, dict):
        return

    # ------------------------------------------------------------------
    # RR2. resolve() sums, reload determinism, and 3-month streak
    # ------------------------------------------------------------------
    print("\nRR2. render_ride.resolve sums and determinism")
    p_idx = pl["principal"]
    principal_sid = pl["towns"][p_idx]["sid"]
    pl_mixed = copy.deepcopy(pl)
    pl_mixed["towns"][p_idx]["honest"] = False
    pl_mixed["towns"][p_idx]["outlaw"] = "ch_rr_dummy_outlaw"
    blob_active = {"wealth_mult": 1.0, "banditry": 60, "corruption": 50}

    orig_h01 = fe.h01
    sums_ok = True
    sums_detail = ""
    try:
        fe.h01 = lambda k: (0.0 if str(k).startswith("render_rob|")
                            else 0.5 if str(k).startswith("render_take|")
                            else orig_h01(k))
        for amt in (0, 1, 7, 1000, 12345):
            for pl_case, blob_case in ((pl, _get_blob(conn, seat_c)), (pl_mixed, blob_active)):
                ride = rr.resolve(copy.deepcopy(pl_case), {}, dict(blob_case), amt, d_ord0, mkey0)
                towns_vals = list((ride.get("towns") or {}).values())
                if (
                    ride.get("carried_d") != amt
                    or ride["delivered_d"] + ride["robbed_d"] + ride["skim_d"] != amt
                    or sum(t["share_d"] for t in towns_vals) != amt
                    or any(t["share_d"] != t["delivered_d"] + t["robbed_d"] + t["skim_d"] for t in towns_vals)
                    or any(min(t["share_d"], t["delivered_d"], t["robbed_d"], t["skim_d"]) < 0 for t in towns_vals)
                    or min(ride["delivered_d"], ride["robbed_d"], ride["skim_d"], ride["to_folk_d"]) < 0
                ):
                    sums_ok = False
                    sums_detail = f"amt={amt} ride={ride}"
                    break
    finally:
        fe.h01 = orig_h01

    # Reload determinism: equal inputs give equal outputs
    st_det1, st_det2 = {}, {}
    ride_det1 = rr.resolve(copy.deepcopy(pl_mixed), st_det1, dict(blob_active), 1000, d_ord0, mkey0)
    ride_det2 = rr.resolve(copy.deepcopy(pl_mixed), st_det2, dict(blob_active), 1000, d_ord0, mkey0)
    det_ok = (ride_det1 == ride_det2 and st_det1 == st_det2)

    # Three months in a row on a state copy must each sum
    st_three = {}
    three_ok = True
    for idx, (mk, do, amt) in enumerate((
        ("1066-04", d_ord0, 950),
        ("1066-05", d_ord0 + 30, 1100),
        ("1066-06", d_ord0 + 61, 1325),
    )):
        r3 = rr.resolve(copy.deepcopy(pl_mixed), st_three, dict(blob_active), amt, do, mk)
        t3 = list(r3["towns"].values())
        if (
            r3["delivered_d"] + r3["robbed_d"] + r3["skim_d"] != amt
            or sum(x["share_d"] for x in t3) != amt
            or any(x["share_d"] != x["delivered_d"] + x["robbed_d"] + x["skim_d"] for x in t3)
        ):
            three_ok = False
            break

    check(
        "RR2 resolve sums across (0, 1, 7, 1000, 12345), nothing negative, deterministic on reload, "
        "and sums across 3 consecutive months",
        sums_ok and det_ok and three_ok,
        sums_detail or f"det_ok={det_ok} three_ok={three_ok}",
    )

    # ------------------------------------------------------------------
    # RR3. forced robbery (outlaw purse statement vs to_folk_d)
    # ------------------------------------------------------------------
    print("\nRR3. forced robbery and outlaw vs folk split")
    pl_rr3 = copy.deepcopy(pl)
    for i, t in enumerate(pl_rr3["towns"]):
        t["outlaw"] = f"ch_rr3_outlaw_{i}" if (i % 2 == 0) else ""
        t["honest"] = (i != 0)
    blob_rr3 = {"wealth_mult": 1.0, "banditry": 60, "corruption": 50}
    orig_h01 = fe.h01
    try:
        fe.h01 = lambda k: (0.0 if str(k).startswith("render_rob|")
                            else 0.5 if str(k).startswith("render_take|")
                            else orig_h01(k))
        ride_rr3 = rr.resolve(pl_rr3, {}, blob_rr3, 1000, d_ord0, mkey0)
    finally:
        fe.h01 = orig_h01

    towns_rr3 = ride_rr3["towns"]
    half_to_all_ok = all(
        t["share_d"] > 0
        and t["robbed_d"] >= (t["share_d"] + 1) // 2
        and t["robbed_d"] <= t["share_d"]
        for t in towns_rr3.values()
        if t["head"]
    )
    outlaw_stmts_ok = all(
        (rr._GOLD_STMT, {"p": t["outlaw"], "d": int(t["robbed_d"])}) in ride_rr3["stmts"]
        for t in towns_rr3.values()
        if t["outlaw"]
    )
    expected_folk = sum(t["robbed_d"] for t in towns_rr3.values() if not t["outlaw"])
    stmt_pence_sum = sum(int(p["d"]) for _q, p in ride_rr3["stmts"])
    check(
        "RR3 with h01 forced and banditry 60, every headed town loses [half, all] of its share; "
        "outlaw towns emit purse stmts, outlaw-less towns add to to_folk_d, and "
        "sum(stmt pence) + to_folk_d == robbed_d + skim_d",
        half_to_all_ok
        and outlaw_stmts_ok
        and expected_folk > 0
        and ride_rr3["to_folk_d"] == expected_folk
        and stmt_pence_sum + ride_rr3["to_folk_d"] == ride_rr3["robbed_d"] + ride_rr3["skim_d"],
        f"ride={ride_rr3}",
    )

    # ------------------------------------------------------------------
    # RR4. no robbery when banditry is 0 whatever the dice
    # ------------------------------------------------------------------
    print("\nRR4. banditry 0 prevents robbery regardless of dice")
    orig_h01 = fe.h01
    try:
        fe.h01 = lambda k: (0.0 if str(k).startswith("render_rob|")
                            else 1.0 if str(k).startswith("render_take|")
                            else orig_h01(k))
        ride_rr4 = rr.resolve(copy.deepcopy(pl), {}, {"banditry": 0, "corruption": 0}, 1000, d_ord0, mkey0)
    finally:
        fe.h01 = orig_h01
    check(
        "RR4 no robbery when banditry is 0 whatever the dice",
        ride_rr4["robbed_d"] == 0
        and ride_rr4["to_folk_d"] == 0
        and all(t["robbed_d"] == 0 and t["outlaw"] == "" for t in ride_rr4["towns"].values()),
        str(ride_rr4),
    )

    # ------------------------------------------------------------------
    # RR5. the skim: one dishonest head vs all honest heads
    # ------------------------------------------------------------------
    print("\nRR5. crooked head skim vs all-honest plan")
    pl_one_crooked = copy.deepcopy(pl)
    for i, t in enumerate(pl_one_crooked["towns"]):
        t["honest"] = (i != p_idx)
    crooked_sid = pl_one_crooked["towns"][p_idx]["sid"]
    crooked_head = pl_one_crooked["towns"][p_idx]["head"]
    blob_rr5 = {"banditry": 0, "corruption": 50}
    ride_crooked = rr.resolve(pl_one_crooked, {}, blob_rr5, 1000, d_ord0, mkey0)
    rc = ride_crooked["towns"][crooked_sid]
    holds_rc = rc["share_d"] - rc["robbed_d"]

    pl_all_honest = copy.deepcopy(pl)
    for t in pl_all_honest["towns"]:
        t["honest"] = True
    ride_honest = rr.resolve(pl_all_honest, {}, blob_rr5, 1000, d_ord0, mkey0)

    check(
        "RR5 with corruption 50, one dishonest head skims > 0 and <= 60% of post-robbery share "
        "with a purse statement paying him while honest peers skim 0; all-honest plan gives skim_d == 0",
        0 < rc["skim_d"] <= int(holds_rc * rr.SKIM_CAP)
        and ride_crooked["skim_d"] == rc["skim_d"]
        and all(ride_crooked["towns"][s]["skim_d"] == 0 for s in ride_crooked["towns"] if s != crooked_sid)
        and ride_crooked["stmts"] == [(rr._GOLD_STMT, {"p": crooked_head, "d": int(rc["skim_d"])})]
        and ride_honest["skim_d"] == 0
        and all(t["skim_d"] == 0 for t in ride_honest["towns"].values())
        and ride_honest["stmts"] == [],
        f"crooked={ride_crooked} honest={ride_honest}",
    )

    # ------------------------------------------------------------------
    # RR6. state["render_rides"] and state["town_reports"] across months & replay
    # ------------------------------------------------------------------
    print("\nRR6. state['render_rides'] and state['town_reports'] bookkeeping")
    st_rr6 = {}
    pl_rr6 = copy.deepcopy(pl)
    pl_rr6["towns"][0]["honest"] = False
    m1_key, m1_day = "1066-04", d_ord0
    m2_key, m2_day = "1066-05", d_ord0 + 30
    r_m1 = rr.resolve(copy.deepcopy(pl_rr6), st_rr6, {"banditry": 60, "corruption": 50}, 1000, m1_day, m1_key)
    rr_state_m1 = copy.deepcopy(st_rr6.get("render_rides") or {})
    tr_state_m1 = copy.deepcopy(st_rr6.get("town_reports") or {})

    m1_ok = (
        set(rr_state_m1.keys()) >= {"mkey", "county", "day", "towns"}
        and rr_state_m1.get("mkey") == m1_key
        and rr_state_m1.get("county") == seat_c
        and rr_state_m1.get("day") == m1_day
        and set(rr_state_m1["towns"].keys()) == set(place_sids)
        and set(tr_state_m1.keys()) == set(place_sids)
        and all(
            set(tr_state_m1[s].keys()) == {"day", "by", "mkey", "render_d", "robbed_d", "said_due_d", "prev_render_d"}
            and tr_state_m1[s]["day"] == m1_day
            and tr_state_m1[s]["by"] == r_m1["towns"][s]["head"]
            and tr_state_m1[s]["mkey"] == m1_key
            and tr_state_m1[s]["render_d"] == r_m1["towns"][s]["delivered_d"]
            and tr_state_m1[s]["robbed_d"] == r_m1["towns"][s]["robbed_d"]
            and tr_state_m1[s]["said_due_d"] == r_m1["towns"][s]["share_d"] - r_m1["towns"][s]["skim_d"]
            and tr_state_m1[s]["prev_render_d"] is None
            for s in place_sids
        )
    )

    r_m2 = rr.resolve(copy.deepcopy(pl_rr6), st_rr6, {"banditry": 60, "corruption": 50}, 1400, m2_day, m2_key)
    tr_state_m2 = copy.deepcopy(st_rr6.get("town_reports") or {})
    m2_ok = all(
        tr_state_m2[s]["prev_render_d"] == r_m1["towns"][s]["delivered_d"]
        and tr_state_m2[s]["render_d"] == r_m2["towns"][s]["delivered_d"]
        and tr_state_m2[s]["said_due_d"] == r_m2["towns"][s]["share_d"] - r_m2["towns"][s]["skim_d"]
        for s in place_sids
    )

    # Re-resolving the SAME month (m2_key) must NOT shift prev_render_d
    r_m2_replay = rr.resolve(copy.deepcopy(pl_rr6), st_rr6, {"banditry": 60, "corruption": 50}, 1800, m2_day, m2_key)
    tr_state_replay = st_rr6.get("town_reports") or {}
    replay_ok = all(
        tr_state_replay[s]["prev_render_d"] == r_m1["towns"][s]["delivered_d"]
        and tr_state_replay[s]["render_d"] == r_m2_replay["towns"][s]["delivered_d"]
        for s in place_sids
    )
    check(
        "RR6 resolve writes state['render_rides'] and state['town_reports'] with "
        "said_due_d == share_d - skim_d, carries month 1 render_d as month 2 prev_render_d, "
        "and does not shift prev_render_d on same-month replay",
        m1_ok and m2_ok and replay_ok,
        f"m1_ok={m1_ok} m2_ok={m2_ok} replay_ok={replay_ok}",
    )

    # ------------------------------------------------------------------
    # RR7. finance_sweep.drain(..., ride=True vs ride=False)
    # ------------------------------------------------------------------
    print("\nRR7. finance_sweep.drain ride flag")
    blob_rr7 = {"banditry": 60, "corruption": 50}
    coin_r_true, info_r_true = fsw.drain({}, ptid, seat_c, blob_rr7, 1000, d_ord0, ride=True)
    coin_r_false, info_r_false = fsw.drain({}, ptid, seat_c, blob_rr7, 1000, d_ord0, ride=False)
    check(
        "RR7 finance_sweep.drain(..., ride=True) returns banditry_mult == 1.0 and graft_mult == 1.0 "
        "on banditry 60 / corruption 50, while ride=False gives both < 1.0",
        info_r_true["banditry_mult"] == 1.0
        and info_r_true["graft_mult"] == 1.0
        and coin_r_true == 1000
        and info_r_false["banditry_mult"] < 1.0
        and info_r_false["graft_mult"] < 1.0
        and coin_r_false < 1000,
        f"ride=True:{info_r_true} ride=False:{info_r_false}",
    )

    # ------------------------------------------------------------------
    # Real month runs (RR8 - RR14): section L harness
    # ------------------------------------------------------------------
    cap = {"render_of": None, "src": 0, "exit": 0, "exits": {}}
    orig_mm, orig_tr = fsw.month_modules, purse.transfer

    def _mm(conn_, fe_, state_, title_list, render_of, *a, **k):
        cap["render_of"] = render_of
        return orig_mm(conn_, fe_, state_, title_list, render_of, *a, **k)

    def _tr(conn_, src, dst, pence, why, **k):
        moved = orig_tr(conn_, src, dst, pence, why, **k)
        if moved and src is None and dst is not None:
            cap["src"] += int(moved)
        if moved and dst is None and src is not None:
            cap["exit"] += int(moved)
            cap["exits"][str(why)] = cap["exits"].get(str(why), 0) + int(moved)
        return moved

    def _strike(day, est, st):
        cap.update({"render_of": None, "src": 0, "exit": 0, "exits": {}})
        fsw.month_modules, purse.transfer = _mm, _tr
        try:
            fe._run_month(conn, day, day.toordinal(), [], st, econ=est)
        finally:
            fsw.month_modules, purse.transfer = orig_mm, orig_tr
        return cap["render_of"] or {}

    w_ord, w_date = econ.world_date(conn)
    day_cur = datetime.date(w_date.year + 2, 1, 1)

    orig_seat_blob = _get_blob(conn, seat_c)
    orig_npc_blob = _get_blob(conn, npc_c)
    orig_ss_off = ss.OFF

    # Mint one clean living outlaw for the probe's month runs (and silence any pre-existing outlaws
    # during the controlled outlaw checks so pick_outlaw deterministically names him).
    pre_outlaws = [
        r[0] for r in ph.rows(
            conn,
            "MATCH (c:Character) WHERE coalesce(c.outlawed, false) = true RETURN c.id ORDER BY c.id",
        )
    ]
    outlaw_cid = "ch_rr_probe_outlaw"
    if not _one(conn, "MATCH (c:Character {id: $id}) RETURN c.id", {"id": outlaw_cid}):
        insert_placeholder_char(conn, outlaw_cid, "Wulfstan Wolfhead", generate_dob(32, w_date), "Male")
    bad_nulls = null_insert_probe._null_columns(conn, "Character", [outlaw_cid])
    if bad_nulls:
        raise RuntimeError(f"NULL string column on minted outlaw: {bad_nulls}")

    try:
        ss.OFF = True

        # --------------------------------------------------------------
        # RR8 & RR9. Conservation (including folk return on outlaw-less
        #            robbery) and player vs NPC render_of ride / drain
        # --------------------------------------------------------------
        print("\nRR8 & RR9. Real month coin conservation and player vs NPC ride/drain")
        for oc in pre_outlaws:
            conn.execute("MATCH (c:Character {id: $id}) SET c.outlawed = false", {"id": oc})
        # Month 1 (RR8/RR9): no outlaw alive -> robbed_d goes to to_folk_d (folk_credit), plus a skim
        conn.execute("MATCH (c:Character {id: $id}) SET c.outlawed = false, c.is_dead = false, c.gold = 0",
                     {"id": outlaw_cid})

        _set_blob(conn, seat_c, dict(orig_seat_blob, wealth_mult=1.0, banditry=60, corruption=50))
        _set_blob(conn, npc_c, dict(orig_npc_blob, wealth_mult=1.0, banditry=60, corruption=50))

        est = econ.load(conn)
        econ.ensure_seeded(conn, est, today_ord=w_ord, d=w_date)
        st = fe._load_state(conn)
        st.setdefault("unrest", {})[ptid] = 0
        (st.get("flight_until") or {}).pop(seat_c, None)
        est["counties"][seat_c]["folk_d"] = max(int(est["counties"][seat_c].get("folk_d") or 0), 50_000)
        est["counties"][npc_c]["folk_d"] = max(int(est["counties"][npc_c].get("folk_d") or 0), 50_000)

        skim_sid_0 = principal_sid
        skim_head_0 = reeves.reeve_of(conn, skim_sid_0, create=False)
        orig_h01 = fe.h01
        orig_honest_of = aud.honest_of
        w0 = _world_coin(conn, est)
        try:
            fe.h01 = lambda k: (0.0 if str(k).startswith("render_rob|")
                                else 0.5 if str(k).startswith("render_take|")
                                else orig_h01(k))
            aud.honest_of = lambda conn_, cid_, h01_, lord_cid_="": (cid_ != skim_head_0)
            ro_8 = _strike(day_cur, est, st)
        finally:
            fe.h01 = orig_h01
            aud.honest_of = orig_honest_of
        w1 = _world_coin(conn, est)

        mine_8 = sum(int(r_.get("mine_d") or 0) for r_ in ro_8.values())
        resid_8 = (w1 - w0) - mine_8 - cap["src"] + cap["exit"]
        rp_8 = ro_8.get(ptid) or {}
        ride_8 = rp_8.get("ride") or {}
        rn_8 = ro_8.get(ntid) or {}

        expected_p_coin = (
            int(rp_8.get("due_d") or 0)
            + int(rp_8.get("mine_d") or 0)
            - int(rp_8.get("short_d") or 0)
            - int(ride_8.get("robbed_d") or 0)
            - int(ride_8.get("skim_d") or 0)
        )
        check(
            "RR8 world coin after the month equals before + known mints - known burns, and "
            "render_of[ptid]['coin'] == due_d + mine_d - short_d - ride robbed_d - ride skim_d",
            resid_8 == 0
            and bool(ride_8)
            and int(ride_8.get("robbed_d") or 0) > 0
            and int(ride_8.get("to_folk_d") or 0) == int(ride_8.get("robbed_d") or 0)
            and int(ride_8.get("skim_d") or 0) > 0
            and int(rp_8.get("coin") or 0) == expected_p_coin,
            f"resid={resid_8} (w {w0}->{w1} mine={mine_8} src={cap['src']} exit={cap['exit']}); "
            f"rp_coin={rp_8.get('coin')} expected={expected_p_coin} ride={ride_8}",
        )

        p_drain_8 = rp_8.get("drain") or {}
        n_drain_8 = rn_8.get("drain") or {}
        check(
            "RR9 player's seat-county title has ride with towns (and drain banditry/graft mult 1.0); "
            "NPC lord's Count title has ride None and drain banditry_mult < 1.0",
            isinstance(ride_8, dict)
            and set((ride_8.get("towns") or {}).keys()) == set(place_sids)
            and float(p_drain_8.get("banditry_mult", 0.0)) == 1.0
            and float(p_drain_8.get("graft_mult", 0.0)) == 1.0
            and rn_8.get("ride") is None
            and float(n_drain_8.get("banditry_mult", 1.0)) < 1.0,
            f"player_drain={p_drain_8} npc_ride={rn_8.get('ride')} npc_drain={n_drain_8}",
        )

        # --------------------------------------------------------------
        # RR10. Forced robbery with one living outlaw present
        # --------------------------------------------------------------
        print("\nRR10. Forced robbery month run with one living outlaw")
        day_cur = _next_month(day_cur)
        mkey_10 = fe._month_key(day_cur)
        conn.execute("MATCH (c:Character {id: $id}) SET c.outlawed = true, c.is_dead = false, c.gold = 25",
                     {"id": outlaw_cid})
        _set_blob(conn, seat_c, dict(orig_seat_blob, wealth_mult=1.0, banditry=60, corruption=0))

        est = econ.load(conn)
        st = fe._load_state(conn)
        est["counties"][seat_c]["folk_d"] = max(int(est["counties"][seat_c].get("folk_d") or 0), 50_000)
        robbed_cnt_before = int((st.get("robbed") or {}).get(seat_c, 0))
        outlaw_g0 = _cgold(conn, outlaw_cid)
        w10_0 = _world_coin(conn, est)

        orig_h01 = fe.h01
        orig_honest_of = aud.honest_of
        try:
            fe.h01 = lambda k: (0.0 if str(k).startswith("render_rob|")
                                else 0.5 if str(k).startswith("render_take|")
                                else orig_h01(k))
            aud.honest_of = lambda conn_, cid_, h01_, lord_cid_="": True
            ro_10 = _strike(day_cur, est, st)
        finally:
            fe.h01 = orig_h01
            aud.honest_of = orig_honest_of

        w10_1 = _world_coin(conn, est)
        mine_10 = sum(int(r_.get("mine_d") or 0) for r_ in ro_10.values())
        resid_10 = (w10_1 - w10_0) - mine_10 - cap["src"] + cap["exit"]

        ride_10 = ((ro_10.get(ptid) or {}).get("ride") or {})
        towns_10 = ride_10.get("towns") or {}
        outlaw_robbed_sum = sum(
            int(t["robbed_d"]) for t in towns_10.values()
            if t.get("outlaw") == outlaw_cid and int(t.get("robbed_d") or 0) > 0
        )
        outlaw_g1 = _cgold(conn, outlaw_cid)
        robbed_cnt_after = int((st.get("robbed") or {}).get(seat_c, 0))

        theft_deeds_ok = True
        for sid, t in sorted(towns_10.items()):
            if not t.get("robbed_d"):
                theft_deeds_ok = False
                break
            drows = ph.rows(
                conn,
                "MATCH (a:Character {id: $actor})-[:INVOLVED_IN {role: 'actor'}]->"
                "(d:Deed {kind: 'theft', ref_id: $ref}) "
                "RETURN d.id, d.victim_id, d.facts ORDER BY d.id",
                {"actor": outlaw_cid, "ref": f"render_{sid}_{mkey_10}"},
            )
            if (
                len(drows) != 1
                or drows[0][0] != f"deed_theft_{outlaw_cid}_render_{sid}_{mkey_10}"
                or drows[0][1] != t["head"]
                or f"pence:{int(t['robbed_d'])}" not in str(drows[0][2] or "")
            ):
                theft_deeds_ok = False
                break

        check(
            "RR10 outlaw's Character.gold rose by exact sum of robbed_d of towns naming him, "
            "theft deeds exist with ref_id 'render_<sid>_<mkey>', and state['robbed'][county] rose",
            resid_10 == 0
            and outlaw_robbed_sum > 0
            and outlaw_g1 - outlaw_g0 == outlaw_robbed_sum
            and theft_deeds_ok
            and robbed_cnt_after == robbed_cnt_before + len(towns_10),
            f"gold {outlaw_g0}->{outlaw_g1} (want +{outlaw_robbed_sum}) "
            f"deeds_ok={theft_deeds_ok} robbed_cnt {robbed_cnt_before}->{robbed_cnt_after} resid={resid_10}",
        )

        # Save a robbed head's reeve_lines from this month (RR13 robbed case) before RR11 runs
        robbed_head_cid = towns_10[place_sids[0]]["head"]
        robbed_head_lines = rr.reeve_lines(conn, robbed_head_cid)

        # --------------------------------------------------------------
        # RR11. One head forced dishonest for the month run
        # --------------------------------------------------------------
        print("\nRR11. One head forced dishonest month run")
        day_cur = _next_month(day_cur)
        mkey_11 = fe._month_key(day_cur)
        _set_blob(conn, seat_c, dict(orig_seat_blob, wealth_mult=1.0, banditry=0, corruption=50))

        est = econ.load(conn)
        st = fe._load_state(conn)
        est["counties"][seat_c]["folk_d"] = max(int(est["counties"][seat_c].get("folk_d") or 0), 50_000)

        crooked_sid_11 = principal_sid
        crooked_head_11 = reeves.reeve_of(conn, crooked_sid_11, create=False)
        _set_cgold(conn, crooked_head_11, 40)
        head_g0 = _cgold(conn, crooked_head_11)
        w11_0 = _world_coin(conn, est)

        orig_honest_of = aud.honest_of
        try:
            aud.honest_of = lambda conn_, cid_, h01_, lord_cid_="": (cid_ != crooked_head_11)
            ro_11 = _strike(day_cur, est, st)
        finally:
            aud.honest_of = orig_honest_of

        w11_1 = _world_coin(conn, est)
        mine_11 = sum(int(r_.get("mine_d") or 0) for r_ in ro_11.values())
        resid_11 = (w11_1 - w11_0) - mine_11 - cap["src"] + cap["exit"]

        ride_11 = ((ro_11.get(ptid) or {}).get("ride") or {})
        towns_11 = ride_11.get("towns") or {}
        t_crooked_11 = towns_11.get(crooked_sid_11) or {}
        skim_11 = int(t_crooked_11.get("skim_d") or 0)
        head_g1 = _cgold(conn, crooked_head_11)

        emb_rows = ph.rows(
            conn,
            "MATCH (a:Character {id: $actor})-[:INVOLVED_IN {role: 'actor'}]->"
            "(d:Deed {kind: 'embezzlement', ref_id: $ref}) "
            "RETURN d.id, d.victim_id, d.facts ORDER BY d.id",
            {"actor": crooked_head_11, "ref": f"settlement_{crooked_sid_11}"},
        )
        emb_deed_ok = (
            len(emb_rows) >= 1
            and any(
                r[0] == f"deed_embezzlement_{crooked_head_11}_{crooked_sid_11}_{mkey_11}"
                and r[1] == pid
                and f"pence:{skim_11}" in str(r[2] or "")
                for r in emb_rows
            )
        )
        check(
            "RR11 dishonest head's Character.gold rose by his skim_d and an embezzlement deed "
            "by him exists with ref_id 'settlement_<sid>'",
            resid_11 == 0
            and skim_11 > 0
            and ride_11.get("skim_d") == skim_11
            and all(int(towns_11[s].get("skim_d") or 0) == 0 for s in towns_11 if s != crooked_sid_11)
            and head_g1 - head_g0 == skim_11
            and emb_deed_ok,
            f"skim_11={skim_11} gold {head_g0}->{head_g1} emb_rows={emb_rows} resid={resid_11}",
        )

        # Save an unrobbed head's reeve_lines from RR11 (banditry 0 -> robbed_d == 0)
        unrobbed_head_lines = rr.reeve_lines(conn, crooked_head_11)

        # --------------------------------------------------------------
        # RR12. render_ride.ledger_lines across steward_gate tiers
        # --------------------------------------------------------------
        print("\nRR12. render_ride.ledger_lines across steward_gate tiers")
        # Use ride_rr3 (which has both robbed towns and a skimming head)
        r_for_ledger = {"ride": ride_rr3, "drain": {"lost": 0, "banditry_mult": 1.0,
                                                    "unrest_mult": 1.0, "graft_mult": 1.0}}
        robbed_sids_12 = [s for s in sorted(ride_rr3["towns"]) if ride_rr3["towns"][s].get("robbed_d")]
        skim_sids_12 = [
            s for s, _t in sorted(
                ((s, t) for s, t in ride_rr3["towns"].items() if t.get("skim_d")),
                key=lambda x: (-int(x[1]["skim_d"]), x[0]),
            )
        ]

        orig_sg = ci.steward_gate
        try:
            ci.steward_gate = lambda conn_, state_, pid_, tid_, mk_: None
            lines_none = rr.ledger_lines(conn, st, ptitle, r_for_ledger, blob_rr3, d_ord0, fm)

            ci.steward_gate = lambda conn_, state_, pid_, tid_, mk_: {
                "cid": "stew_probe", "skill": 4, "tier": "low", "dishonest": False
            }
            lines_low = rr.ledger_lines(conn, st, ptitle, r_for_ledger, blob_rr3, d_ord0, fm)

            ci.steward_gate = lambda conn_, state_, pid_, tid_, mk_: {
                "cid": "stew_probe", "skill": 16, "tier": "high", "dishonest": False
            }
            lines_high = rr.ledger_lines(conn, st, ptitle, r_for_ledger, blob_rr3, d_ord0, fm)
            drain_high = ci.drain_lines(conn, st, ptitle, r_for_ledger, blob_rr3, d_ord0, fm)
        finally:
            ci.steward_gate = orig_sg

        expected_rob_labels = [
            f"The {ride_rr3['towns'][s]['style'].lower()} of {ride_rr3['towns'][s]['name']} "
            f"was robbed on the road ({fm.fmt_lsd(int(ride_rr3['towns'][s]['robbed_d']))} taken)"
            for s in robbed_sids_12
        ]
        expected_high_skim_labels = [
            f"The {ride_rr3['towns'][s]['style'].lower()} of {ride_rr3['towns'][s]['name']} "
            f"keeps back {fm.fmt_lsd(int(ride_rr3['towns'][s]['skim_d']))}"
            for s in skim_sids_12
        ]
        check(
            "RR12 ledger_lines emits one 'was robbed on the road' line per robbed town; "
            "steward_gate None -> no skim line; tier 'low' -> 'The reeves' accounts seem thin'; "
            "tier 'high' (dishonest False) -> names each skimming head with his exact sum",
            [l["label"] for l in lines_none] == expected_rob_labels
            and not any("keeps back" in l["label"] or "seem thin" in l["label"] for l in lines_none)
            and [l["label"] for l in lines_low] == expected_rob_labels + ["The reeves' accounts seem thin"]
            and [l["label"] for l in lines_high] == expected_rob_labels + expected_high_skim_labels
            and drain_high == lines_high,
            f"none={lines_none} low={lines_low} high={lines_high}",
        )

        # --------------------------------------------------------------
        # RR13. reeve_lines(conn, head_cid)
        # --------------------------------------------------------------
        print("\nRR13. render_ride.reeve_lines and riding_heads")
        non_head_lines_p = rr.reeve_lines(conn, pid)
        non_head_lines_o = rr.reeve_lines(conn, outlaw_cid)
        r_heads = rr.riding_heads(st)
        check(
            "RR13 reeve_lines returns 2 lines when robbed, 1 line when not robbed, and [] for a "
            "soul who heads nothing",
            len(robbed_head_lines) == 2
            and "At the last account day you brought the render of " in robbed_head_lines[0]
            and "Outlaws robbed you on the road to the keep that day" in robbed_head_lines[1]
            and len(unrobbed_head_lines) == 1
            and "At the last account day you brought the render of " in unrobbed_head_lines[0]
            and "The month before it was " in unrobbed_head_lines[0]
            and non_head_lines_p == []
            and non_head_lines_o == []
            and set(r_heads.values()) == set(place_sids),
            f"robbed={robbed_head_lines} unrobbed={unrobbed_head_lines} non_head={non_head_lines_p}",
        )

        # --------------------------------------------------------------
        # RR14. Fallback when render_ride.resolve raises
        # --------------------------------------------------------------
        print("\nRR14. Fallback when render_ride.resolve raises")
        day_cur = _next_month(day_cur)
        _set_blob(conn, seat_c, dict(orig_seat_blob, wealth_mult=1.0, banditry=60, corruption=50))
        est = econ.load(conn)
        st = fe._load_state(conn)
        est["counties"][seat_c]["folk_d"] = max(int(est["counties"][seat_c].get("folk_d") or 0), 50_000)

        orig_resolve = rr.resolve

        def _boom(*_a, **_k):
            raise RuntimeError("forced resolve failure for RR14")

        w14_0 = _world_coin(conn, est)
        try:
            rr.resolve = _boom
            ro_14 = _strike(day_cur, est, st)
        finally:
            rr.resolve = orig_resolve
        w14_1 = _world_coin(conn, est)
        mine_14 = sum(int(r_.get("mine_d") or 0) for r_ in ro_14.values())
        resid_14 = (w14_1 - w14_0) - mine_14 - cap["src"] + cap["exit"]

        rp_14 = ro_14.get(ptid) or {}
        check(
            "RR14 with render_ride.resolve patched to raise, the month still runs and the player's "
            "title gets coin == mine_d + paid_d with ride None",
            resid_14 == 0
            and rp_14.get("ride") is None
            and int(rp_14.get("paid_d") or 0) > 0
            and int(rp_14.get("coin") or 0) == int(rp_14.get("mine_d") or 0) + int(rp_14.get("paid_d") or 0),
            f"rp_14={rp_14} resid_14={resid_14}",
        )

        # RR15 (review 2026-11-12): the lord's eyes see the SAME cap the month applies - the render
        # the reeves gather is what the county's commons HOLD (finance_engine._folk_take), so a
        # county whose folk cannot pay shows every honest reeve short in the book, not just the crooked
        sid15 = place_sids[0]
        orig_folk = rr._county_folk_d
        try:
            rr._county_folk_d = lambda _c, _county: 10 ** 9
            f_rich = rr.live_town_figures(conn, pid, sid15, state=None)
            rr._county_folk_d = lambda _c, _county: 0
            f_poor = rr.live_town_figures(conn, pid, sid15, state=None)
        finally:
            rr._county_folk_d = orig_folk
        check(
            "RR15 live_town_figures stops at what the county's commons hold: a penniless commons "
            "shows less than a full one (the mine's share aside), a full one is the uncapped render",
            f_rich is not None and f_poor is not None
            and int(f_rich["render_d"]) > 0 and int(f_poor["render_d"]) < int(f_rich["render_d"]),
            f"rich={f_rich} poor={f_poor}",
        )
    finally:
        ss.OFF = orig_ss_off
        _set_blob(conn, seat_c, orig_seat_blob)
        _set_blob(conn, npc_c, orig_npc_blob)
        for oc in pre_outlaws:
            conn.execute("MATCH (c:Character {id: $id}) SET c.outlawed = true", {"id": oc})


def main():
    print("=== render_ride_probe (Living Towns P3: the render ride) ===")
    work = tempfile.mkdtemp(prefix="render_ride_probe_",
                            dir=os.environ.get("SOVEREIGN_PROBE_WORK_DIR") or None)
    db = conn = None
    try:
        src = ph.resolve_src_db()
        if not os.path.exists(src):
            check("RR0 source world exists", False, f"no world at {src}")
        else:
            db, conn = ph.open_world(ph.fresh_world(work, src, "render_ride_probe"))
            ph.assert_single_identity()
            run_probe(conn)
            ph.assert_single_identity()
    except Exception as exc:
        import traceback
        traceback.print_exc()
        check("RR0 probe ran without crashing", False, str(exc))
    finally:
        if db is not None:
            ph.close_world(db, conn)
        shutil.rmtree(work, ignore_errors=True)

    print(f"\n=== {len(PASSED)} passed, {len(FAILED)} failed ===")
    return 1 if FAILED else 0


if __name__ == "__main__":
    sys.exit(main())
