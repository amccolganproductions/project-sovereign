"""
spectacle_crowd_probe.py - Public Justice Spectacle Crowd Budget & Dawn Priority Seeding (OI-1073).

Run through the runner (it hands this probe a pristine world copy):
    backend/.venv/Scripts/python.exe backend/db/run_probes.py --probe spectacle_crowd_probe

Sections:
  B1. dawn hanging budget - street_crowd.budget() lifts by SPECTACLE_BOOST (1.5) inside a dawn
                            hanging's crowd window, ignores other towns/castles/other dates, and
                            reverts cleanly outside the window
  B2. noon stocks budget  - street_crowd.budget() lifts above market-day boost during noon stocks'
                            crowd hour, drops back after the crowd disperses (even while the
                            subject stays held in the stocks), and never stacks over FAIR_BOOST
  D1. dawn priority seed  - _seed_town_street() / seed_street() at 06:00 dawn seeds the condemned
                            subject and WATCHING spectators FIRST before sleeping/normal residents,
                            respecting tight caps, idempotency, noble exclusion, and no duplicates
  D2. noon priority seed  - at 12:00 noon stocks/flogging on a busy market day, held subjects
                            (even anchored outside the town) and WATCHING spectators seed FIRST
                            ahead of ordinary shoppers within tight caps
  D3. memo & held guards  - SEED_MEMO resets when a spectacle enters its crowd/walkout window
                            mid-quarter-hour; subjects in `held` (parley/away) are never hijacked
"""
import datetime
import json
import os
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.dirname(HERE))
if not os.environ.get("SOVEREIGN_WORLD_DIR"):
    print("REFUSING to run: SOVEREIGN_WORLD_DIR unset - use the runner "
          "(the live world must never be opened by a probe).")
    sys.exit(2)
os.environ.setdefault("SOVEREIGN_NO_LLM", "1")

import kuzu  # noqa: E402
import move_engine  # noqa: E402
import tick_engine  # noqa: E402
from db import death_engine  # noqa: E402
from db import deeds  # noqa: E402
from db import justice_engine as je  # noqa: E402
from db import justice_model as jm  # noqa: E402
from db import probe_fixtures  # noqa: E402
from db import public_justice as pj  # noqa: E402
from db import punishments as pun  # noqa: E402
from db import shire_session  # noqa: E402
from db import street_crowd as sc  # noqa: E402
from db import town_fair  # noqa: E402
from db import world_paths  # noqa: E402
from db.schedule_model import resolve_schedule, _is_market_day  # noqa: E402

PASS = 0
FAIL = 0
LOCS = {}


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


def _today_ord(conn):
    row = _one(conn, "MATCH (g:GameState) RETURN g.current_date")
    return row[0].toordinal() if row and row[0] else 389000


def _set_clock(conn, abs_min):
    d = datetime.date.fromordinal(max(1, int(abs_min) // 1440))
    conn.execute("MATCH (g:GameState) SET g.current_date = $d, g.current_time = $t",
                 {"d": d, "t": int(abs_min) % 1440})


def _clear_street(town):
    for cid in [c for c, loc in list(LOCS.items()) if loc == town]:
        LOCS.pop(cid, None)
    sc.SEED_MEMO.clear()


def _soul(conn, cid, at, *, placeholder=False, noble=False, roles=None):
    conn.execute("MATCH (c:Character {id: $id}) DETACH DELETE c", {"id": cid})
    probe_fixtures.create_cypher(
        conn, "CREATE (c:Character {id: $id, name: $id, gold: 0, health: 100})", {"id": cid})
    conn.execute(
        "MATCH (c:Character {id: $id}) SET c.is_placeholder = $p, c.is_noble = $n, "
        "c.roles = $r, c.dob = $dob",
        {"id": cid, "p": bool(placeholder), "n": bool(noble),
         "r": list(roles if roles is not None else ["Townsman"]),
         "dob": datetime.date(1030, 3, 1)})
    conn.execute("MATCH (c:Character {id: $id}), (l:LocationNode {id: $l}) "
                 "CREATE (c)-[:LOCATED_IN]->(l)", {"id": cid, "l": at})


def _case(conn, key, crime, who, county, victim="", accuser="", court="shire",
          state="bound_over", minted=1440 * 400):
    conn.execute("MATCH (k:CaseNode {id: $id}) DELETE k", {"id": f"case_{key}"})
    cid = je.mint_case(conn, key, crime, accused_id=who, victim_id=victim, accuser_id=accuser,
                       county_id=county, court=court, minted_minute=minted, state=state,
                       detail={"identified": True})
    return je.case_of(conn, cid)


def _pick_watchers(prefix, ev_id, doom, want, n):
    out, i = [], 0
    while len(out) < n and i < 800:
        cid = f"{prefix}_{i}"
        drawn = pj._h01(f"{cid}|{ev_id}|watch") < pj.CROWD_SHARE[doom]
        if drawn == want:
            out.append(cid)
        i += 1
    return out


def _pick_ordinary_day(conn, town, start_ord):
    for k in range(30):
        d = datetime.date.fromordinal(start_ord + k)
        dk = town_fair.day_kind(conn, town, d)
        if not dk["market"] and dk["fair"] is None and not dk["feast"]:
            return d
    return datetime.date.fromordinal(start_ord)


def _base_budget(conn, town):
    floor = sc.BUDGET_BY_KIND.get(sc.place_kind(conn, town), sc.BUDGET_BY_KIND["Town"])
    return max(float(floor), sc.resident_count(conn, town) * sc.STREET_SHARE)


def _pick_substrate(conn):
    towns = []
    for (cty,) in _rows(conn, "MATCH (c:LocationNode) WHERE c.type = 'County' "
                              "RETURN c.id ORDER BY c.id"):
        t = pun._town_of(conn, cty)
        if t:
            towns.append((cty, t[0]))
    if not towns:
        return None, None, None, None, None
    county, town = towns[0]
    other = next((t for _c, t in towns if t != town), None)
    house_row = _one(
        conn, "MATCH (s:LocationNode {id: $s})-[:CONTAINS]->(b:LocationNode) "
              "WHERE b.type = 'Structure' RETURN b.id ORDER BY b.id LIMIT 1", {"s": town})
    fort_row = _one(
        conn, "MATCH (f:LocationNode) WHERE f.type = 'Fortification' "
              "RETURN f.id ORDER BY f.id LIMIT 1")
    return county, town, other, (house_row[0] if house_row else town), (fort_row[0] if fort_row else None)


def section_b1_d1_d3(conn, county, town, other, house, fort, pid):
    print("\nB1. dawn hanging budget boost")
    shire_session.sheriff_of(conn, county, create=True)
    ord_day = _pick_ordinary_day(conn, town, _today_ord(conn) + 35)
    other_ord = _pick_ordinary_day(conn, town, ord_day.toordinal() + 10)
    # Sentence the afternoon before ord_day so next_dawn lands at 06:00 on ord_day.
    sent_min = (ord_day.toordinal() - 1) * 1440 + jm.SHIRE_HOUR * 60
    _soul(conn, "sc_h_cond", at=house)
    _soul(conn, "sc_h_eye", at=house)
    case = _case(conn, "sc_hang", "murder", "sc_h_cond", county,
                 victim="sc_h_eye", accuser="sc_h_eye", court="shire", state="bound_over",
                 minted=sent_min - 60)
    _set_clock(conn, sent_min)
    r = je.apply_doom(conn, case, "hang", by="shire", at_abs=sent_min)
    ev_id = pun.exec_event_id(case["id"])
    s = pj.get(conn, ev_id)
    check("B1 dawn hanging staged on ordinary day",
          bool(r.get("ok") and s and s["doom"] == "hang" and s["town"] == town), str(s))
    if not s:
        return
    dawn = s["start"]
    dawn_day = datetime.date.fromordinal(dawn // 1440)
    base = _base_budget(conn, town)
    normal_b = int(round(base))
    boosted_b = int(round(base * sc.SPECTACLE_BOOST))

    _set_clock(conn, dawn - 120)
    b_before = sc.budget(conn, town)
    check("B1 two hours before dawn keeps normal ordinary budget",
          b_before == normal_b, f"{b_before} != {normal_b}")

    _set_clock(conn, dawn - 15)
    b_gather = sc.budget(conn, town)
    check("B1 during pre-dawn gather window budget lifts by SPECTACLE_BOOST (1.5)",
          b_gather == boosted_b and b_gather > normal_b, f"{b_gather} vs {boosted_b} (norm {normal_b})")

    _set_clock(conn, dawn)
    b_dawn = sc.budget(conn, town)
    check("B1 at 06:00 dawn budget stays lifted by SPECTACLE_BOOST",
          b_dawn == boosted_b, f"{b_dawn} != {boosted_b}")
    check("B1 budget(other_ord) during dawn clock stays unboosted (date purity)",
          sc.budget(conn, town, other_ord) == normal_b,
          f"{sc.budget(conn, town, other_ord)} != {normal_b}")

    if other:
        _set_clock(conn, dawn)
        b_other_now = sc.budget(conn, other)
        b_other_plain = sc.budget(conn, other, other_ord)
        # Compare against other's own day budget without spectacle
        _set_clock(conn, dawn - 120)
        b_other_before = sc.budget(conn, other)
        check("B1 another town is unaffected by this town's spectacle",
              b_other_now == b_other_before, f"{b_other_now} != {b_other_before} (plain {b_other_plain})")
    if fort:
        _set_clock(conn, dawn)
        check("B1 castle grounds keep CASTLE_BUDGET (20)",
              sc.budget(conn, fort) == sc.CASTLE_BUDGET, str(sc.budget(conn, fort)))

    _set_clock(conn, dawn + 60)
    b_after = sc.budget(conn, town)
    check("B1 one hour after dawn budget reverts to normal",
          b_after == normal_b, f"{b_after} != {normal_b}")
    check("B1 explicit now_min=dawn boosts even when DB clock is later",
          sc.budget(conn, town, now_min=dawn) == boosted_b,
          f"{sc.budget(conn, town, now_min=dawn)} != {boosted_b}")

    # ------------------------------------------------------------------
    print("\nD1. 06:00 dawn priority seeding (condemned + WATCHING first)")
    watchers = _pick_watchers("sc_dw", ev_id, "hang", True, 12)
    sleepers = _pick_watchers("sc_ds", ev_id, "hang", False, 10)
    noble_w = _pick_watchers("sc_dn", ev_id, "hang", True, 1)[0]
    for i, cid in enumerate(watchers):
        _soul(conn, cid, at=house, placeholder=(i >= 6))
    for i, cid in enumerate(sleepers):
        _soul(conn, cid, at=house, placeholder=(i >= 5))
    _soul(conn, noble_w, at=house, noble=True)
    # Mark two watchers as HAS_MET with player so met-watcher tier is exercised.
    if pid:
        for cid in watchers[:2]:
            conn.execute("MATCH (p:Character {id: $p}), (c:Character {id: $c}) "
                         "CREATE (p)-[:HAS_MET]->(c)", {"p": pid, "c": cid})

    # Tight cap at 06:00 dawn: condemned FIRST, then WATCHING residents ONLY, no duplicates, <= cap
    _set_clock(conn, dawn)
    _clear_street(town)
    n1 = move_engine.seed_street(town, cap=8)
    on_street = sorted(c for c, loc in LOCS.items() if loc == town and c != pid)
    check("D1 tight cap=8 seeds exactly 8 at 06:00 dawn",
          n1 == 8 and len(on_street) == 8, f"n1={n1} len={len(on_street)}")
    check("D1 condemned subject is prioritized FIRST into the street",
          "sc_h_cond" in on_street, str(on_street))
    others_8 = [c for c in on_street if c != "sc_h_cond"]
    acts_8 = {c: (resolve_schedule(conn, c) or {}).get("activity") for c in others_8}
    check("D1 remaining 7 slots under tight cap are all WATCHING spectators",
          len(others_8) == 7 and all(a == pj.WATCH_ACTS["hang"] for a in acts_8.values()),
          str(acts_8))
    n2 = move_engine.seed_street(town, cap=8)
    on_street_2 = [c for c, loc in LOCS.items() if loc == town and c != pid]
    check("D1 second call is idempotent (0 newly seeded, no duplicates, cap respected)",
          n2 == 0 and len(on_street_2) == 8 and len(set(on_street_2)) == 8,
          f"n2={n2} len={len(on_street_2)}")

    # Full default (boosted) budget at 06:00 dawn
    _clear_street(town)
    n_full = move_engine.seed_street(town)
    full_street = {c for c, loc in LOCS.items() if loc == town and c != pid}
    full_cap = sc.budget(conn, town)
    seeded_our_w = [c for c in watchers if c in full_street]
    seeded_sleepers = [c for c in sleepers if c in full_street]
    check("D1 default 06:00 dawn seed populates condemned + substantial WATCHING crowd",
          "sc_h_cond" in full_street and len(seeded_our_w) >= 10 and n_full >= 11,
          f"n_full={n_full} our_w={len(seeded_our_w)} cond={'sc_h_cond' in full_street}")
    check("D1 sleeping non-watchers and noble are NOT pulled onto dawn street",
          not seeded_sleepers and noble_w not in full_street,
          f"sleepers={seeded_sleepers} noble={noble_w in full_street}")
    check("D1 live street count stays within boosted budget",
          len(full_street) <= full_cap, f"{len(full_street)} > {full_cap}")

    # Direct _seed_town_street test with already containing condemned (duplicate guard)
    _clear_street(town)
    LOCS["sc_h_cond"] = town
    already = {"sc_h_cond"}
    memo = {"bucket": sc.seed_bucket(dawn_day, dawn % 1440), "next": 0, "tries": 0}
    n_dir = move_engine._seed_town_street(town, 5, already, memo, dawn_day, dawn % 1440, set(), pid)
    dir_street = [c for c, loc in LOCS.items() if loc == town and c != pid]
    check("D1 direct _seed_town_street respects pre-existing condemned without double-counting",
          n_dir == 4 and len(dir_street) == 5 and "sc_h_cond" in dir_street,
          f"n_dir={n_dir} street={dir_street}")

    # ------------------------------------------------------------------
    print("\nD3. SEED_MEMO mid-bucket activation & held/parley guard")
    # 05:15 is in the same 15-min bucket (5, 1) as 05:25; crowd_lo is 05:30 (jitter opens 05:22).
    _clear_street(town)
    _set_clock(conn, dawn - 45)  # 05:15: before any watcher's crowd_lo - 8 (05:22)
    move_engine.seed_street(town)
    pre_bucket = sc.SEED_MEMO.get(town, {}).get("bucket")
    _set_clock(conn, dawn - 35)  # 05:25: same 15-min bucket, early watchers enter window
    same_bucket = sc.seed_bucket(dawn_day, (dawn - 35) % 1440)
    move_engine.seed_street(town)
    mid_street = {c for c, loc in LOCS.items() if loc == town and c != pid}
    # At 05:25 some watchers have jitter <= -5; check sig updated and tries were reset cleanly
    check("D3 SEED_MEMO detects mid-bucket spectacle crowd activation",
          pre_bucket == same_bucket and bool(sc.SEED_MEMO.get(town, {}).get("pj")),
          f"buckets={pre_bucket}/{same_bucket} memo={sc.SEED_MEMO.get(town)} street={len(mid_street)}")

    # Held/parley guard: condemned in `held` must NEVER be yanked onto the street
    _set_clock(conn, dawn)
    _clear_street(town)
    memo_h = {"bucket": sc.seed_bucket(dawn_day, dawn % 1440), "next": 0, "tries": 0}
    move_engine._seed_town_street(town, 6, set(), memo_h, dawn_day, dawn % 1440, {"sc_h_cond"}, pid)
    check("D3 condemned subject in held/parley set is NOT yanked onto the street",
          LOCS.get("sc_h_cond") != town, f"loc={LOCS.get('sc_h_cond')}")

    # Cleanly mark the dawn hanging pardoned so it doesn't interfere with later sections
    conn.execute("MATCH (e:EventNode {id: $id}) SET e.state = 'pardoned'", {"id": ev_id})
    pj.bump()
    _set_clock(conn, dawn)
    check("B1 pardoned spectacle immediately drops budget back to normal",
          sc.budget(conn, town) == normal_b, f"{sc.budget(conn, town)} != {normal_b}")


def section_b2_d2(conn, county, town, other, house, pid):
    print("\nB2. noon stocks budget boost & crowd-hour expiry")
    _soul(conn, "sc_st_thief", at=house)
    _soul(conn, "sc_st_eye", at=house)
    # Also stage a flogged villager anchored in `other` (not directly in town's resident pool!)
    _soul(conn, "sc_fl_out", at=other or house)
    base_min = (_today_ord(conn) + 75) * 1440 + 9 * 60 + 30
    _set_clock(conn, base_min)
    c_st = _case(conn, "sc_stocks", "theft", "sc_st_thief", county,
                 victim="sc_st_eye", accuser="sc_st_eye", court="hall", state="accused",
                 minted=base_min - 30)
    c_fl = _case(conn, "sc_flog", "assault", "sc_fl_out", county,
                 victim="sc_st_eye", accuser="sc_st_eye", court="hall", state="accused",
                 minted=base_min - 20)
    je.apply_doom(conn, c_st, "stocks", by="lord", at_abs=base_min)
    je.apply_doom(conn, c_fl, "flog", by="lord", at_abs=base_min + 1)
    ev_st = f"ev_pj_{c_st['id']}"
    ev_fl = f"ev_pj_{c_fl['id']}"
    s_st = pj.get(conn, ev_st)
    s_fl = pj.get(conn, ev_fl)
    check("B2 noon stocks and flogging staged on market day",
          bool(s_st and s_fl and s_st["start"] == s_fl["start"]), f"{s_st} {s_fl}")
    if not s_st:
        return
    noon = s_st["start"]
    noon_day = datetime.date.fromordinal(noon // 1440)
    _set_clock(conn, noon)
    pj.fire_due(conn, noon, blocked=set(), locations={})

    base = _base_budget(conn, town)
    dk = town_fair.day_kind(conn, town, noon_day)
    day_boost = sc.MARKET_DAY_BOOST if _is_market_day(town, noon_day) else 1.0
    f_boost, _ = town_fair.budget_boost(conn, town, noon_day)
    plain_noon_b = int(round(base * max(day_boost, f_boost)))
    spec_noon_b = int(round(base * max(day_boost, f_boost, sc.SPECTACLE_BOOST)))

    _set_clock(conn, noon + 20)
    b_noon_crowd = sc.budget(conn, town)
    check("B2 during noon stocks crowd window budget reaches SPECTACLE_BOOST (above market day)",
          b_noon_crowd == spec_noon_b and (f_boost >= sc.SPECTACLE_BOOST or b_noon_crowd > plain_noon_b),
          f"got={b_noon_crowd} exp={spec_noon_b} plain_mkt={plain_noon_b} dk={dk}")

    _set_clock(conn, noon + pj.CROWD_MIN + 20)
    b_post_crowd = sc.budget(conn, town)
    check("B2 after crowd hour ends budget drops back to normal day budget (even while stocks hold)",
          b_post_crowd == plain_noon_b, f"{b_post_crowd} != {plain_noon_b}")

    # Fair non-stacking check on any chartered town
    chartered = None
    for (sid,) in _rows(conn, "MATCH (s:LocationNode) WHERE s.type = 'Settlement' "
                              "RETURN s.id ORDER BY s.id"):
        if town_fair.fair_held(conn, sid):
            chartered = sid
            break
    if chartered:
        fd = town_fair.fair_dates(conn, chartered, noon_day.year)
        if fd:
            fair_noon = fd[1].toordinal() * 1440 + 12 * 60
            fev_id = "ev_pj_sc_fair_nonstack"
            conn.execute("MATCH (e:EventNode {id: $id}) DELETE e", {"id": fev_id})
            conn.execute(
                "CREATE (e:EventNode {id: $id, description: 'Fair stocks test', "
                "type: $t, fort_id: '', room_id: $r, room_name: '', "
                "subject_id: 'sc_st_thief', target_id: '', thread_id: '', "
                "template_key: 'public_stocks', state: 'scheduled', juiciness: 6, "
                "is_public: true, abs_minute: $abs, duration_min: 60, "
                "created_date: $day, rumor_t0: 0, detail: $det})",
                {"id": fev_id, "t": pj.SPECTACLE_TYPE, "r": chartered,
                 "abs": fair_noon, "day": fd[1],
                 "det": json.dumps({"doom": "stocks", "town": chartered})})
            pj.bump()
            fbase = _base_budget(conn, chartered)
            got_fb = sc.budget(conn, chartered, now_min=fair_noon + 15)
            exp_fb = int(round(fbase * town_fair.FAIR_BOOST))
            check("B2 spectacle on a fair day keeps FAIR_BOOST (1.75) without stacking",
                  got_fb == exp_fb, f"{got_fb} != {exp_fb}")
            conn.execute("MATCH (e:EventNode {id: $id}) DELETE e", {"id": fev_id})
            pj.bump()

    # ------------------------------------------------------------------
    print("\nD2. 12:00 noon stocks/flogging priority seeding")
    noon_w = _pick_watchers("sc_nw", ev_st, "stocks", True, 8)
    for i, cid in enumerate(noon_w):
        _soul(conn, cid, at=house, placeholder=(i >= 4))
    _set_clock(conn, noon + 15)
    _clear_street(town)
    memo = {"bucket": sc.seed_bucket(noon_day, (noon + 15) % 1440), "next": 0, "tries": 0}
    n_noon = move_engine._seed_town_street(
        town, 6, set(), memo, noon_day, (noon + 15) % 1440, set(), pid)
    street_n = [c for c, loc in LOCS.items() if loc == town and c != pid]
    check("D2 tight cap=6 at busy market noon seeds held stocks & outside-anchored flog subjects FIRST",
          n_noon == 6 and len(street_n) == 6
          and "sc_st_thief" in street_n and "sc_fl_out" in street_n,
          f"n={n_noon} street={street_n}")
    rem_n = [c for c in street_n if c not in ("sc_st_thief", "sc_fl_out")]
    rem_acts = {c: (resolve_schedule(conn, c) or {}).get("activity") for c in rem_n}
    check("D2 remaining 4 slots at busy noon go FIRST to WATCHING spectators ahead of ordinary shoppers",
          len(rem_n) == 4 and all(a in pj.WATCHING for a in rem_acts.values()),
          str(rem_acts))


def main():
    print("=== spectacle crowd probe (OI-1073) ===")
    db = kuzu.Database(world_paths.db_file())
    conn = kuzu.Connection(db)
    try:
        je.configure(conn)
        deeds.configure(conn)
        pun.ensure_schema(conn)
        death_engine.ensure_schema(conn)
        move_engine.configure(conn, lambda: LOCS)
        tick_engine.configure(conn, None, lambda: LOCS)
        pid_row = _one(conn, "MATCH (p:Character) WHERE 'Player' IN p.roles RETURN p.id ORDER BY p.id")
        pid = pid_row[0] if pid_row else None
        county, town, other, house, fort = _pick_substrate(conn)
        check("substrate: county town found", bool(county and town), f"{county} {town}")
        if not town:
            return
        print(f"  county={county} town={town} other={other} house={house} fort={fort}")
        section_b1_d1_d3(conn, county, town, other, house, fort, pid)
        section_b2_d2(conn, county, town, other, house, pid)
    finally:
        del conn
        db.close()
    print(f"\n=== {PASS} passed, {FAIL} failed ===")
    sys.exit(0 if FAIL == 0 else 1)


if __name__ == "__main__":
    main()
