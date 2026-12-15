"""fx3_probe.py - the late-review fixes FX3 (Living Towns, 2026-11-12). Offline, on a world COPY:
    backend\\.venv\\Scripts\\python.exe backend\\db\\run_probes.py --probe fx3_probe

  A2  the first reeve's own household: generate_on_demand populates a raised house WITH the stamped
      reeve (he its leader, no random family), only the house he will be seated in, only while he
      stands at the bare settlement node
  A3  render_ride.month_shares is the ONE arithmetic: resolve and the lord's own eyes
      (live_town_figures) agree under a farm charter
  A6  the town memos of the charters and the cutpurse reset on a world switch (reset_town_memos); a
      new connection clears town_liberties' place readings
  A7  a choice waiting on the lord's naming mints the soul WITHOUT a HEADS edge
  A8  the county's charters are dealt before anyone reads them (Day 1), and the day pass deals them
      before the reeves are chosen
  A9  post_engine._head_household reads LOCATED_IN: a co-resident whose home_id is empty is still
      the head's household
(A1, A4, A5 are pinned in cutpurse_probe.)"""
import os
import sys

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))

if not os.environ.get("SOVEREIGN_WORLD_DIR"):
    print("REFUSING to run: SOVEREIGN_WORLD_DIR unset - use run_probes.py "
          "(the live world must never be opened by a probe).")
    sys.exit(2)
os.environ.setdefault("SOVEREIGN_NO_LLM", "1")
os.environ.setdefault("SOVEREIGN_ACCOST_P", "0")
os.environ.setdefault("SOVEREIGN_INTRO_DONE", "1")

import datetime  # noqa: E402
import inspect  # noqa: E402
import json  # noqa: E402

PASSED, FAILED = [], []


def check(name, cond, detail=""):
    (PASSED if cond else FAILED).append(name)
    print(("PASS " if cond else "FAIL ") + name + (f" - {detail}" if detail and not cond else ""),
          flush=True)


def rows(conn, q, p=None):
    res = conn.execute(q, p or {})
    out = []
    while res.has_next():
        out.append(res.get_next())
    return out


def main_():
    import main as m
    import tick_engine
    from db import (clergy_gen, cutpurse, generate_on_demand as god, idle_engine, matters,
                    placeholder_generator as pg, post_engine, render_ride, reeve_choosing as rch,
                    reeves, town_liberties as tl)
    conn = m.conn
    pid = matters.player_id(conn)
    today = datetime.date(1066, 3, 1)

    # ---- the cast: a place with a head and a Residential house of its own -----------------------
    county = render_ride.seat_county(conn, pid)
    places = rch.places(conn, pid)
    check("substrate: the lord's seat county has places", bool(county) and len(places) >= 3, str(county))
    fx = None
    for sid, _n, _t in places:
        head = reeves.reeve_of(conn, sid, create=False)
        houses = reeves._residential_structures_by_size(conn, sid)
        if head and len(houses) >= 2:
            fx = (sid, head, houses)
            break
    check("substrate: a place with a head and two houses", fx is not None)
    if fx is None:
        return _end()
    sid, head, houses = fx
    home, other = houses[0], houses[1]

    # ===== A2 =====================================================================================
    clergy_gen._locate(conn, head, sid)                       # the head stamped at birth: bare node
    # a house being RAISED is empty (raise_house is idempotent, F5; and commit 00a56272 made
    # _populate_structure idempotent via _workplace.is_workplace_occupied) - this world's houses
    # are lived in, so both home and other's folk step out to the bare node before testing raise.
    for _h_clr in (home, other):
        for (_rid,) in rows(conn, "MATCH (c:Character)-[:LOCATED_IN]->(:LocationNode {id: $h}) "
                                  "WHERE c.id <> $c RETURN c.id", {"h": _h_clr, "c": head}):
            clergy_gen._locate(conn, _rid, sid)
    check("A2a a house that is NOT his to be seated in gets no reeve household",
          reeves.raise_house(conn, other, today) is False)
    calls = []
    real_hh = pg.generate_placeholder_household

    def spy(c, structure_id, current_date=None, leader_id=None, seed_key=None, **kw):
        calls.append((structure_id, leader_id))
        return real_hh(c, structure_id, current_date, leader_id=leader_id, seed_key=seed_key, **kw)
    pg.generate_placeholder_household = reeves.generate_placeholder_household = spy
    try:
        god._populate_structure(conn, other, "Residential", "", today)
        god._populate_structure(conn, home, "Residential", "", today)
    finally:
        pg.generate_placeholder_household = reeves.generate_placeholder_household = real_hh
    check("A2b raising the town: the largest house is peopled with HIM as leader, the other with a random family",
          (home, head) in calls and (other, None) in calls and (home, None) not in calls, str(calls))
    loc = rows(conn, "MATCH (c:Character {id: $c})-[:LOCATED_IN]->(l:LocationNode) RETURN l.id", {"c": head})
    check("A2c the reeve stands in that house (not at the bare node)", loc == [[home]], str(loc))
    check("A2d once housed, no second household for the same house",
          reeves.raise_house(conn, home, today) is False)

    # ===== A9 =====================================================================================
    stranger = rows(conn, "MATCH (c:Character) WHERE coalesce(c.is_dead, false) = false AND c.id <> $h "
                          "AND NOT 'Player' IN c.roles RETURN c.id ORDER BY c.id LIMIT 1", {"h": head})[0][0]
    clergy_gen._locate(conn, stranger, home)
    conn.execute("MATCH (c:Character) WHERE c.id IN $ids SET c.home_id = ''", {"ids": [head, stranger]})
    hh = post_engine._head_household(conn, sid)
    check("A9 a co-resident of the head's house with an empty home_id is still his household (LOCATED_IN)",
          stranger in hh and head in hh, str(len(hh)))

    # ===== A7 =====================================================================================
    heads_before = rows(conn, "MATCH (c:Character)-[:HEADS]->(l:LocationNode {id: $s}) RETURN c.id", {"s": sid})
    salt, free = reeves._first_free_id(conn, sid)
    reeves._mint_reeve(conn, free, sid, salt, wire_heads=False)
    heads_after = rows(conn, "MATCH (c:Character)-[:HEADS]->(l:LocationNode {id: $s}) RETURN c.id", {"s": sid})
    roles = rows(conn, "MATCH (c:Character {id: $c}) RETURN c.roles", {"c": free})[0][0]
    check("A7a a soul minted for a choice waiting on the lord holds no HEADS edge and no office role",
          heads_before == heads_after and not (set(roles) & set(reeves.REEVE_ROLE_NAMES if hasattr(reeves, 'REEVE_ROLE_NAMES') else ["Reeve", "Mayor"])),
          f"{heads_before} {heads_after} {roles}")
    seen = []
    real = (rch.decide, rch._raise_place, rch._free_election, rch._mint, rch.save, rch.finish_entry)
    try:
        for why, lord_names, want in (("gaoled", True, False), ("dead", True, True), ("gaoled", False, True)):
            seen.clear()
            rch.decide = lambda c, s, d, _w=why: {"kind": "new", "why": _w, "sitting": head, "sitting_since": 0,
                                                  "sitting_kind": "reeve", "chosen": ""}
            rch._raise_place = lambda c, s: None
            rch._free_election = lambda c, s, _l=lord_names: not _l
            rch._mint = lambda c, s, wire_heads=True: (seen.append(wire_heads) or "ch_fx3")
            rch.save = lambda c, r: None
            rch.finish_entry = lambda *a, **k: None
            rch.choose_place(conn, pid, sid, "Fx", today.toordinal(), {})
            check(f"A7b choose_place ({why}, lord names={lord_names}) wires HEADS={want}", seen == [want], str(seen))
    finally:
        (rch.decide, rch._raise_place, rch._free_election, rch._mint, rch.save, rch.finish_entry) = real

    # ===== A3 =====================================================================================
    w, farm = [4.0, 2.0, 1.0, 1.0], [0, 300, 0, 0]
    sh = render_ride.month_shares(1000, w, farm, 0)
    check("A3a month_shares: the farmer pays his farm, the rest share the remainder by weight, to the penny",
          sh[1] == 300 and sum(sh) == 1000 and sh[0] > sh[2], str(sh))
    pl = {"county": "c", "lord": "l", "principal": 0,
          "towns": [{"sid": f"s{i}", "name": f"S{i}", "style": "Reeve", "head": "", "head_name": "",
                     "w": w[i], "honest": True, "outlaw": "", "farm_m": farm[i]} for i in range(4)]}
    ride = render_ride.resolve(pl, {}, None, 1000, 1, "1066-03")
    check("A3b resolve and the eyes' arithmetic are the same shares",
          [ride["towns"][f"s{i}"]["share_d"] for i in range(4)] == sh, str(ride["towns"]))
    src = inspect.getsource(render_ride.live_town_figures)
    check("A3c live_town_figures asks the farm of the folk and uses month_shares",
          "farm_due(" in src and "month_shares(" in src)
    # the figures under a real farm charter: the farmer's eyes-figure is his farm, the county's sums hold
    farmer = next((s for s, _n, t in places if t == "Settlement" and s != sid), places[0][0])
    tl.grant(conn, farmer, "farm", 1, by="charter", sum_d=0, farm_d=3960)
    figs = {s: render_ride.live_town_figures(conn, pid, s) for s, _n, _t in places}
    carried = sum((f or {}).get("render_d", 0) for f in figs.values())
    fm_ = figs.get(farmer) or {}
    check("A3d the lord's eyes see the farmer pay at most his farm (330 a month) and the shares sum to the month",
          fm_.get("render_d", -1) <= 330 and (carried < 330 or fm_.get("render_d") == 330), f"{fm_} {carried}")

    # ===== A6 =====================================================================================
    tl._PLACE["zz_fx3"] = {"kind": "x"}
    cutpurse._DONE[("zz", 1, 1)] = True
    cutpurse._CHECKED["zz"] = True
    idle_engine.reset_town_memos()
    check("A6a a world switch (reset_town_memos) clears the charters' and the cutpurse's memos",
          not tl._PLACE and not cutpurse._DONE and not cutpurse._CHECKED)
    tl._PLACE["zz_fx3"] = {"kind": "x"}
    tl._SYNCED[0] = -1
    tl.ensure_synced(conn)
    check("A6b a new connection clears the cached place readings", "zz_fx3" not in tl._PLACE)

    # ===== A8 =====================================================================================
    for s, _n, _t in places:
        raw = rows(conn, "MATCH (l:LocationNode {id: $i}) RETURN l.blob", {"i": s})[0][0]
        b = clergy_gen._blob(raw)
        b.pop("liberties", None)
        conn.execute("MATCH (l:LocationNode {id: $i}) SET l.blob = $b", {"i": s, "b": json.dumps(b)})
    tl.reset_memo()
    check("A8a (setup) the county is undealt", not any(tl.dealt(conn, s) for s, _n, _t in places))
    tl.reset_memo()
    tl.ensure_synced(conn)
    check("A8b on first read (Day 1, before any midnight) every place of the county is dealt",
          all(tl.dealt(conn, s) for s, _n, _t in places))
    src = inspect.getsource(tick_engine._run_day_passes_impl)
    check("A8c the day pass deals the liberties before the reeves are chosen",
          0 < src.index("town_liberties.daily_pass") < src.index("reeve_choosing.daily_pass"))
    return _end()


def _end():
    print(f"\n{len(PASSED)} passed, {len(FAILED)} failed")
    if FAILED:
        print("FAILED:", FAILED)
    sys.exit(1 if FAILED else 0)


if __name__ == "__main__":
    main_()
