"""
war_ambition_p2_probe - the host a ruler raises for the war he is preparing, and
the friends he seeks (war-ambition P2; plans/war-ambition.md, Revision 1 items 2,
3, 4 and 6). Offline, on a COPY of the world:
    backend/.venv/Scripts/python.exe backend/db/run_probes.py --probe war_ambition_p2_probe

  A  the pure rules and readers: an NPC host's book is no retinue (the muster's
     cap and the hall's garrison read it as an NPC book), the sensed-threat hook
  B  the NPC host in ruler_ai.month (in memory, on the real world): at the stage
     "host" the ruler drills one level and raises a company, every penny paid to
     the folk (the world's coin is unchanged); the month after, the drill and the
     wage are billed; the war engine's _judged_edge reads the same record; no
     marshal (none seated, or one in a cell) means no drill; short arms go on the
     county's wants, not a burn; the stand-down; an unpaid host breaks up; the
     war work (muster yard or barracks) is the goal when no slot is free; a
     replayed month is a no-op; the same world gives the same month
  C  the war-pact (alliances): a consent carries "against"; the offer is allowed
     on a live ambition in place of a marriage; the marriage rule stays for the
     idle offer; promised_allies counts it; it lapses QUIETLY (no alliance_broken)
     when the ambition dies without a war and holds when the war comes; the AI
     offers it from the stage "friends" only, to the target's rival, and writes the
     lord into `sought`; the signs fold into the ambition record
  D  the marriage hook (matches): the rulers at the stage "friends" are the ones
     seeking a house to marry into
"""
import copy
import datetime
import json
import os
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.dirname(HERE))

if not os.environ.get("SOVEREIGN_WORLD_DIR"):
    print("REFUSING to run: SOVEREIGN_WORLD_DIR unset - use run_probes.py "
          "(the live world must never be opened by a probe).")
    sys.exit(2)
os.environ.setdefault("SOVEREIGN_NO_LLM", "1")

import kuzu  # noqa: E402
from db import world_paths  # noqa: E402

PASS = 0
FAIL = 0


def check(label, ok, detail=""):
    global PASS, FAIL
    if ok:
        PASS += 1
        print(f"  ok    {label}")
    else:
        FAIL += 1
        print(f"  FAIL  {label}  {detail}")


def rows(conn, q, p=None):
    res = conn.execute(q, p or {})
    out = []
    while res.has_next():
        out.append(res.get_next())
    return out


def today_ord(conn):
    r = rows(conn, "MATCH (g:GameState) RETURN g.current_date")
    return r[0][0].toordinal() if r and r[0][0] else datetime.date(1066, 1, 1).toordinal()


BOLD = {"boldness": 60, "compassion": 0, "greed": 0, "honour": 0, "rationality": 0,
        "sociability": 0, "vengefulness": 0, "zeal": 0, "ambition": 60}


class _Vals:
    """temperament.values_for patched: chosen tempers for chosen souls."""

    def __init__(self, temperament, table):
        self.t, self.real, self.table = temperament, temperament.values_for, table

    def __enter__(self):
        real, table = self.real, self.table

        def fake(conn, cids):
            out = real(conn, [c for c in cids if c not in table]) if cids else {}
            for c in cids:
                if c in table:
                    out[c] = dict(table[c])
            return out
        self.t.values_for = fake
        return self

    def __exit__(self, *a):
        self.t.values_for = self.real


def build_ctx(conn, fe, d, state):
    """The month's ctx as finance_engine._run_month hands it to the ruler AI."""
    from db import finance_sweep as fsw
    titles, lieges, demesne = fe._bulk_world(conn)
    county_blobs = {}
    for tid, drow in demesne.items():
        if drow.get("county"):
            county_blobs[drow["county"]] = fsw._blob(drow)
    by_holder = {}
    for t in sorted(titles.values(), key=lambda t: t["id"]):
        if t["holder"]:
            by_holder.setdefault(t["holder"], []).append(t)
    for holder, held in by_holder.items():
        top = max(held, key=lambda t: fe._TIER_ORDER.get(t["tier"], 0))
        tier_n = fe.fm.HOUSEHOLD_TIER.get(top["tier"], 2)
        wages, _heads = fe._wage_quota(tier_n)
        wages += fe.herald_wage(conn, holder)
        top["_wages"] = wages
        top["_lights"] = fe.fm.lighting_cost(tier_n, d.month)
    return {"titles": titles, "lieges": lieges, "demesne": demesne,
            "gold_delta": {tid: 0 for tid in titles}, "county_blobs": county_blobs,
            "module_stmts": [], "state": state, "day": d, "today_ord": d.toordinal()}


def npc_rulers(ctx):
    by = {}
    for tid in sorted(ctx["titles"]):
        t = ctx["titles"][tid]
        if t.get("holder") and not t.get("is_player"):
            by.setdefault(t["holder"], []).append(t)
    out = []
    for h, held in sorted(by.items()):
        top = max(held, key=lambda t: {"Count": 1, "Duke": 2, "King": 3,
                                       "Emperor": 4}.get(t["tier"], 0))
        cs = [(t["id"], ctx["demesne"][t["id"]]["county"]) for t in held
              if t["tier"] == "Count" and t["id"] in ctx["demesne"]
              and ctx["demesne"][t["id"]].get("county")]
        out.append((h, top["id"], cs))
    return out


# ------------------------------------------------------------------------- A

def section_pure():
    print("A  the pure rules and readers")
    from db import finance_military as fm
    from db import ruler_ai as ra
    st = {"military": {"T": {"retinue": 0, "drill": "hard", "walls": 0, "npc_book": True,
                             "companies": [{"kind": "spears", "size": 20}]}}}
    check("an NPC host's book keeps the muster's own cap (no sworn retinue)",
          fm.knight_cap(st, "T", default=7) == 7)
    check("... though its drill and companies are read for the edge",
          fm.drill_edge(st, "T") == fm.DRILL_EDGE["hard"] and fm.company_edge(st, "T") > 0)
    st["military"]["P"] = {"retinue": 0, "drill": "hard", "walls": 0, "patrol": 0, "escort": 0}
    check("a book without the NPC mark and no walls is still a retinue of none (the player's rule)",
          fm.knight_cap(st, "P", default=7) == 0)
    st["military"]["Q"] = {"retinue": 3, "drill": "none", "walls": 0, "npc_book": True}
    check("a sworn retinue is never read as an NPC book", fm.knight_cap(st, "Q", default=7) == 3)
    st["military"]["R"] = {"retinue": 0, "drill": "none", "walls": 2, "patrol": 0, "escort": 0}
    check("an NPC walls book still keeps the caller's cap", fm.knight_cap(st, "R", default=7) == 7)
    fin = {"ruler_ai": {"rulers": {"T": {"threat_until": 100}}}}
    check("the sensed-threat hook reads rulers[top].threat_until against the day",
          ra.sensed_threat(fin, "T", 99) and not ra.sensed_threat(fin, "T", 100)
          and not ra.sensed_threat(fin, "U", 1) and not ra.sensed_threat({}, "T", 1)
          and not ra.sensed_threat(None, "T", 1))
    check("the host works are the ones that give a company slot",
          set(ra.HOST_WORKS) == {"muster_yard", "barracks"})


# ------------------------------------------------------------------------- B

class Scene:
    """One ruler of the real world, his county given a muster yard (or not), the
    war state patched to hold an ambition of his at a chosen stage."""

    def __init__(self, conn, fe, d0):
        from db import finance_works as fw
        self.conn, self.fe, self.fw, self.d0 = conn, fe, fw, d0
        ctx0 = build_ctx(conn, fe, d0, copy.deepcopy(fe._load_state(conn)))
        self.base = fe._load_state(conn)
        self.pick = None
        for holder, top, cs in npc_rulers(ctx0):
            for ctid, county in cs:
                if rows(conn, "MATCH (c:LocationNode {id: $c})-[:CONTAINS]->(l:LocationNode) "
                              "WHERE l.type IN ['Settlement', 'Fortification'] RETURN l.id ORDER BY l.id LIMIT 1",
                        {"c": county}) and fw._seat_fort_of(conn, county):
                    self.pick = (holder, top, ctid, county, cs)
                    break
            if self.pick:
                break
        self.ok = self.pick is not None
        if self.ok:
            self.holder, self.top, self.ctid, self.county, self.cs = self.pick
            self.pool = [self.top] + [c for c, _ in self.cs if c != self.top]

    def months_on(self, n):
        d = self.d0
        for _ in range(n):
            d = (d + datetime.timedelta(days=32)).replace(day=1)
        return d

    def fresh(self, arms=10.0):
        from db import econ
        st = copy.deepcopy(self.base)
        st["ruler_ai"] = {"building": {}}
        st["npc_debt"] = {}
        st.pop("military", None)
        e = econ.load(self.conn)
        c_ = econ.county(e, self.county)
        c_["stock"]["arms_crate"] = float(arms)
        c_.setdefault("extra_want", {}).clear()
        return st, e

    def amb(self, stage="host", goal=0):
        return {"target_top": "ZZ_target", "cause": "cb_border_raid", "since": self.d0.toordinal() - 90,
                "stage": stage, "stage_since": self.d0.toordinal() - 30, "chest_goal_d": goal,
                "host_goal": 900, "sought": [], "signs": {}, "why": ["host"], "ruler": self.holder,
                "judged_m": 0, "best_gap": 1.0, "progress_m": 0, "patience_m": 12}

    def month(self, st, e, n, amb=None, gold=60000, income=0, works=("muster_yard",), marshal=True,
              wants=False, strength0=True, fighting=False):
        """Month n on one state: (ctx, res). `income` is credited to the top (a month's render)."""
        from db import ruler_ai as ra, temperament, war_engine
        ctx = build_ctx(self.conn, self.fe, self.months_on(n), st)
        ctx["econ"] = e
        if strength0:
            for t_ in ctx["titles"].values():
                t_["military_strength"] = 0
        for p in self.pool:
            ctx["titles"][p]["gold"] = 0
        ctx["titles"][self.ctid]["gold"] = gold
        if income:
            ctx["gold_delta"][self.top] += income
            ctx["titles"][self.top]["gold"] = max(0, int(ctx["titles"][self.top]["gold"]))
        for _t, cty in self.cs:
            # the war works a world happens to hold are put aside: the scene says what stands
            blob_ = ctx["county_blobs"][cty]
            wk_ = self.fw.works_of(blob_)
            for key in ("muster_yard", "barracks"):
                wk_["built"].pop(key, None)
            blob_["works"] = wk_
        blob = ctx["county_blobs"][self.county]
        wk = self.fw.works_of(blob)
        for key in works:
            if key not in wk["built"]:
                self.fw.mark_built(wk, key, self.d0.toordinal() - 400)
        blob["works"] = wk
        war_st = {"ambitions": {self.top: amb}} if amb else {}
        real_ws, real_mf, real_wb = war_engine._load_state, ra._marshal_free, ra.wants_to_build
        real_at_war = ra._wars_by_top
        war_engine._load_state = lambda conn: war_st
        ra._marshal_free = lambda conn, holder: bool(marshal)
        ra.wants_to_build = lambda tid, mkey, vals: bool(wants)
        if fighting:
            ra._wars_by_top = lambda conn: {self.top}
        try:
            with _Vals(temperament, {self.holder: BOLD}):
                res = ra.month(self.conn, ctx)
        finally:
            war_engine._load_state, ra._marshal_free, ra.wants_to_build = real_ws, real_mf, real_wb
            ra._wars_by_top = real_at_war
        return ctx, res


def coin_unchanged(ctx, res):
    """The month moved coin between purses and folk only: nothing minted, nothing burned."""
    return sum(ctx["gold_delta"].values()) + sum((res.get("folk_credit") or {}).values())


def section_host(conn, fe, d0):
    print("B  the NPC host in ruler_ai.month")
    from db import econ
    from db import finance_military as fm
    from db import ruler_ai as ra
    from db import war_engine as we
    S = Scene(conn, fe, d0)
    if not S.ok:
        check("an NPC ruler with a fort county and a place to muster (SKIP: none)", True)
        return
    top, county = S.top, S.county
    print(f"    ruler {S.holder} ({top}), county {county}")

    # B1: month one at the stage "host"
    st, e = S.fresh(arms=10.0)
    arms0 = float(econ.county(e, county)["stock"]["arms_crate"])
    price = max(1, int(econ.price_d(e, county, "arms_crate")))
    ctx, res = S.month(st, e, 0, amb=S.amb())
    book = (st.get("military") or {}).get(top) or {}
    rm = st["ruler_ai"]["rulers"][top]
    comps = book.get("companies") or []
    check("B1 the ruler drills one level (none -> some) through drill_next / promote",
          book.get("drill") == "some" and "drill_next" not in book, str(book))
    check("B1 and raises a company from the muster yard, home county named",
          len(comps) == 1 and comps[0].get("home_county") == county
          and comps[0].get("kind") in fm.COMPANY_KINDS and comps[0].get("home_loc"), str(comps))
    check("B1 the book is an NPC book (retinue 0, marked), the muster keeps its own cap",
          book.get("npc_book") is True and book.get("retinue") == 0
          and fm.knight_cap(st, top, default=7) == 7)
    stock1 = float(econ.county(e, county)["stock"]["arms_crate"])
    check("B1 the arms came out of the county's store (2 crates) at its price, paid to the folk",
          abs((arms0 - stock1) - fm.COMPANY_ARMS_CRATES) < 1e-6
          and (res["folk_credit"].get(county) or 0) >= fm.COMPANY_ARMS_CRATES * price
          and rm.get("arms_bought") == fm.COMPANY_ARMS_CRATES,
          f"stock {arms0}->{stock1} credit {res['folk_credit']} price {price}")
    check("B1 the world's coin is unchanged (every penny left a purse for the folk)",
          coin_unchanged(ctx, res) == 0, str(coin_unchanged(ctx, res)))
    check("B1 the war engine's judged edge reads the same record (drill and company edge up)",
          fm.drill_edge(st, top) == fm.DRILL_EDGE["some"] and fm.company_edge(st, top) > 0)
    check("B1 the signs are plain data on the ruler's record",
          rm.get("war_signs") == {"drill": "some", "companies": 1, "arms_bought": 2}
          and json.loads(json.dumps(rm["war_signs"])) == rm["war_signs"], str(rm.get("war_signs")))
    check("B1 the want for arms is cleared once the company is raised", not rm.get("arms_want"))

    # B2: month two: the drill and the wage are billed to the folk
    ctx2, res2 = S.month(st, e, 1, amb=S.amb())
    book2 = st["military"][top]
    spec = fm.COMPANY_KINDS[comps[0]["kind"]]
    seat = S.cs[0][1] if S.cs else county
    billed = (res2["folk_credit"].get(seat) or 0)
    check("B2 the drill in force and the company's wage are billed to the folk (seat / home county)",
          billed >= fm.DRILL_COST_M["some"] and (res2["folk_credit"].get(county) or 0) >= spec["wage"]
          and coin_unchanged(ctx2, res2) == 0, f"{res2['folk_credit']}")
    check("B2 the drill goes up a level while the host is wanted and the savings carry it",
          book2.get("drill") == "hard", str(book2.get("drill")))
    check("B2 the one muster yard has one slot: no second company",
          len(book2.get("companies") or []) == 1)

    # B3: determinism and the replay
    gd1 = json.dumps(ctx2["gold_delta"], sort_keys=True)
    res2b = ra.month(conn, ctx2)
    check("B3 a replayed month is a no-op (the month cursor)",
          json.dumps(ctx2["gold_delta"], sort_keys=True) == gd1 and not res2b["folk_credit"])
    outs = []
    for _ in range(2):
        s_, e_ = S.fresh(arms=10.0)
        c_, r_ = S.month(s_, e_, 0, amb=S.amb())
        outs.append((json.dumps(c_["gold_delta"], sort_keys=True),
                     json.dumps(s_.get("military"), sort_keys=True),
                     json.dumps(r_["folk_credit"], sort_keys=True),
                     json.dumps(s_["ruler_ai"]["rulers"][top], sort_keys=True)))
    check("B3 the same world gives the same month", outs[0] == outs[1])

    # B4: no marshal, no drill
    st, e = S.fresh()
    ctx, res = S.month(st, e, 0, amb=S.amb(), marshal=False)
    book = (st.get("military") or {}).get(top) or {}
    st0, e0 = S.fresh()
    _c0, r0 = S.month(st0, e0, 0, amb=None)
    # Argon (war-ambition P2 review 10-26): a missing marshal stops the DRILL only - a company needs
    # no marshal, so it is still raised (and its arms and wage still reach the folk); the
    # month names the vacancy for the post-commit fill
    check("B4 no marshal (none seated, or one in a cell): no drill, the company is raised all the same, "
          "no coin made",
          book.get("drill", "none") == "none" and len(book.get("companies") or []) == 1
          and coin_unchanged(ctx, res) == 0, str(book))
    check("B4 ... and the month names the vacant marshal's seat, for the fill after the commit",
          any(x.get("kind") == "marshal_fill" and x.get("ruler") == S.holder
              for x in res["descriptors"]), str(res["descriptors"]))
    # a drill already running stops when the marshal is taken
    st, e = S.fresh()
    S.month(st, e, 0, amb=S.amb())
    S.month(st, e, 1, amb=S.amb(), marshal=False)
    check("B4 a marshal taken: the drill in force stops",
          st["military"][top]["drill"] == "none", str(st["military"][top]))
    # ... and is not BILLED for the month it did not drill (it was, before the marshal was read)
    seat_c = S.cs[0][1] if S.cs else county
    st_a, e_a = S.fresh()
    S.month(st_a, e_a, 0, amb=S.amb())
    _ca, res_a = S.month(st_a, e_a, 1, amb=S.amb())
    st_b, e_b = S.fresh()
    S.month(st_b, e_b, 0, amb=S.amb())
    _cb, res_b = S.month(st_b, e_b, 1, amb=S.amb(), marshal=False)
    check("B4 a drill with no marshal is not billed: the seat's folk lose the drill's month",
          (res_a["folk_credit"].get(seat_c) or 0) - (res_b["folk_credit"].get(seat_c) or 0)
          >= fm.DRILL_COST_M["some"], f"{res_a['folk_credit']} vs {res_b['folk_credit']}")
    # a landless duke or king (no Count title) raises his host from the county he lives in; one
    # with no county at all stands his host down rather than ride free for ever
    st_l, e_l = S.fresh()
    ctx_l, _r = S.month(st_l, e_l, 0, amb=S.amb())
    real_hc, real_mf = ra._home_county, ra._marshal_free

    def landless(home):
        ra._home_county = lambda conn_, holder_: home
        ra._marshal_free = lambda conn_, holder_: True
        ctx_l["titles"][top]["gold"] = 900000
        h = {"titles": ctx_l["titles"], "gold_delta": {}, "state": st_l,
             "res": {"folk_credit": {}, "descriptors": [], "blobs": set()}, "econ_st": e_l,
             "blobs": ctx_l["county_blobs"], "tid": top, "holder": S.holder, "tier": "Duke",
             "rm": st_l["ruler_ai"]["rulers"][top], "counties": [], "pool": [top], "amb": S.amb(),
             "fighting": False, "net": 0, "gold": 900000, "reserve": 0,
             "d_ord": S.months_on(1).toordinal()}
        try:
            return ra._npc_host(conn, h), h
        finally:
            ra._home_county, ra._marshal_free = real_hc, real_mf
    out_l, h_l = landless(county)
    check("B4 a landless duke's drill is paid to the folk of the county he lives in",
          (h_l["res"]["folk_credit"].get(county) or 0) >= fm.DRILL_COST_M["some"]
          and out_l["spent"] > 0, f"{h_l['res']['folk_credit']} {out_l}")
    out_l2, h_l2 = landless("")
    book_l = st_l["military"][top]
    check("B4 a ruler with no county and no home stands his host down (no free host for ever)",
          book_l["drill"] == "none" and not book_l["companies"] and out_l2["spent"] == 0
          and not h_l2["res"]["folk_credit"], str(book_l))

    # B5: short arms go on the wants list, not a burn
    st, e = S.fresh(arms=0.0)
    ctx, res = S.month(st, e, 0, amb=S.amb())
    book = (st.get("military") or {}).get(top) or {}
    ew = econ.county(e, county).get("extra_want") or {}
    check("B5 the store holds no arms: no company yet",
          not book.get("companies"), str(book.get("companies")))
    check("B5 the want for arms is on the county's list, for the merchants to answer",
          f"arms:npc:{top}" in ew and "arms_crate" in ew[f"arms:npc:{top}"], str(ew))
    check("B5 nothing is burned or spent on the arms (no outland surcharge)",
          coin_unchanged(ctx, res) == 0 and st["ruler_ai"]["rulers"][top].get("arms_bought", 0) == 0)
    econ.county(e, county)["stock"]["arms_crate"] = 6.0
    ctx, res = S.month(st, e, 1, amb=S.amb())
    book = st["military"][top]
    ew = econ.county(e, county).get("extra_want") or {}
    check("B5 the arms arrive: the company is raised and the want comes off the list",
          len(book.get("companies") or []) == 1 and f"arms:npc:{top}" not in ew, f"{book} {ew}")

    # B6: the stand-down
    st, e = S.fresh()
    S.month(st, e, 0, amb=S.amb())
    S.month(st, e, 1, amb=S.amb())
    assert st["military"][top]["drill"] != "none"
    _c, _r = S.month(st, e, 2, amb=None, gold=300, income=0)
    book = st["military"][top]
    check("B6 no war, no ambition, and the money going: the drill stops and the companies disband",
          book["drill"] == "none" and not book["companies"], str(book))
    check("B6 ... and the signs go with them",
          "war_signs" not in st["ruler_ai"]["rulers"][top]
          and any(x.get("kind") == "stand_down" for x in st.get("npc_ai_log") or []))
    st, e = S.fresh()
    S.month(st, e, 0, amb=S.amb())
    S.month(st, e, 1, amb=S.amb())
    S.month(st, e, 2, amb=None, gold=900000, income=30000)
    check("B6 a rich ruler whose month pays keeps the host he has",
          st["military"][top]["drill"] != "none" and st["military"][top]["companies"],
          f"{st['military'][top]} {(st.get('npc_ai_log') or [])[-4:]}")
    st, e = S.fresh()
    S.month(st, e, 0, amb=S.amb())
    S.month(st, e, 1, amb=S.amb())
    S.month(st, e, 2, amb=S.amb("friends"), gold=900)
    check("B6 ... and a ruler still nursing his war is not stood down by the rule (his host breaks "
          "only where he cannot pay it; nothing is minted to keep it)",
          not any(x.get("kind") == "stand_down" for x in st.get("npc_ai_log") or []))
    st, e = S.fresh()
    S.month(st, e, 0, amb=S.amb())
    S.month(st, e, 1, amb=S.amb())
    S.month(st, e, 2, amb=None, gold=300, fighting=True)
    check("B6 a ruler at war does not stand down",
          not any(x.get("kind") == "stand_down" for x in st.get("npc_ai_log") or []))

    # B7: an unpaid host breaks up, the purse never goes under nothing
    st, e = S.fresh()
    S.month(st, e, 0, amb=S.amb())
    ctx, res = S.month(st, e, 1, amb=S.amb("friends"), gold=0)
    book = st["military"][top]
    check("B7 a purse that cannot meet the month loses the drill and the company",
          book["drill"] == "none" and not book["companies"], str(book))
    check("B7 ... and no title is left under nothing, no coin made",
          all(int(ctx["titles"][p]["gold"]) + int(ctx["gold_delta"].get(p, 0)) >= 0
              for p in S.pool) and coin_unchanged(ctx, res) == 0)

    # B8: the war work is the goal when no slot is free
    st, e = S.fresh()
    ctx, res = S.month(st, e, 0, amb=S.amb("host", goal=49000), gold=50000, works=(), wants=False)
    started = [s for s in res["starts"] if s["top"] == top]
    key = (st["ruler_ai"]["building"].get(started[0]["county"]) or {}).get("key") if started else None
    check("B8 at the stage host with no company slot, a muster yard or barracks is begun "
          "(from the war's money, whatever his roll or his reserve for the chest)",
          bool(started) and key in ra.HOST_WORKS, f"{started} {key}")
    st, e = S.fresh()
    ctx, res = S.month(st, e, 0, amb=S.amb("chest", goal=49000), gold=50000, works=(), wants=False)
    check("B8 at another stage the same ruler, the same purse, builds nothing",
          not [s for s in res["starts"] if s["top"] == top])
    st, e = S.fresh()
    ctx, res = S.month(st, e, 0, amb=S.amb("host"), gold=50000, works=("muster_yard", "barracks"),
                       wants=False)
    check("B8 with a slot free after the company is raised he builds no war work",
          not [s for s in res["starts"] if s["top"] == top])

    # B9: the signs fold into the ambition record (war_engine, the only writer of the war state)
    st, e = S.fresh()
    S.month(st, e, 0, amb=S.amb())
    from db import alliances

    class _C:
        pass
    cx = _C()
    cx._judge_state = st
    a = S.amb()
    j = {"chest_goal": 1000, "chest_have": 250}
    we._ambition_signs(conn, cx, top, a, j)
    check("B9 the ambition record carries the signs: chest share, drill, companies, envoys, arms bought",
          a["signs"] == {"chest": 0.25, "drill": "some", "companies": 1, "envoys": [],
                         "arms_bought": 2} and a["sought"] == [], str(a["signs"]))
    del alliances


# ------------------------------------------------------------------------- C

def _free_realms(conn, we, alliances, d0, need=4):
    """Independent realms with a ruler (a COPY of the world: vassalage cut)."""
    ctx = we.WarContext(conn, d0)
    tops, seen = [], set()
    for e in sorted(we._evaluators(conn)):
        r = ctx.ruler_of(e)
        if not r or r in seen or ctx.strength(e) <= 0:
            continue
        if alliances.realm_key(conn, e) != e:
            continue
        if e != ctx.realm_top(e):
            conn.execute("MATCH (t:TitleNode {id: $t})-[r:DE_FACTO_VASSAL_OF]->(:TitleNode) DELETE r",
                         {"t": e})
        tops.append(e)
        seen.add(r)
        if len(tops) >= need:
            break
    we._EVAL_CACHE.clear()
    return tops


def section_pact(conn, d0):
    print("C  the war-pact")
    from db import alliances as al
    from db import diplomacy as dp
    from db import war_engine as we
    dp.ensure_schema(conn)
    al.ensure_schema(conn)
    we._configured["done"] = False
    we.configure(conn)
    tops = _free_realms(conn, we, al, d0)
    pid = dp.player_id(conn)
    ctx = we.WarContext(conn, d0)
    tops = [t for t in tops if ctx.ruler_of(t) != pid]
    if len(tops) < 3:
        check(f"three independent NPC realms (SKIP: {len(tops)})", True)
        return
    A, D, X = tops[:3]
    ra_, rd_, rx_ = (ctx.ruler_of(t) for t in (A, D, X))
    day = d0
    for a_, b_ in ((A, X), (X, D), (A, D)):
        for x_, y_ in ((ctx.ruler_of(a_), ctx.ruler_of(b_)), (ctx.ruler_of(b_), ctx.ruler_of(a_))):
            for rel in ("MARRIED_TO", "BETROTHED_TO"):
                conn.execute(f"MATCH (x:Character {{id: $x}})-[m:{rel}]->(y:Character {{id: $y}}) DELETE m",
                             {"x": x_, "y": y_})
    al.invalidate()
    amb = {"target_top": D, "cause": "cb_border_raid", "since": day - 60, "stage": "friends",
           "stage_since": day - 20, "chest_goal_d": 100, "host_goal": 10, "sought": [], "signs": {},
           "why": ["friends"], "ruler": ra_, "judged_m": 0, "best_gap": 1.0, "progress_m": 0,
           "patience_m": 12}

    def set_war(ambs):
        we._save_state(conn, {"ambitions": ambs} if ambs else {})
        al.invalidate()

    set_war({A: amb})
    check("C1 the marriage rule stays for the idle offer (no bond, no ordinary pact)",
          al.offer_why(conn, A, X) == "no marriage binds your houses")
    check("C1 a live ambition on the target lets a war-pact be offered in its place",
          al.offer_why(conn, A, X, D) == "")
    check("C1 ... but only on the target he is nursing",
          al.offer_why(conn, A, X, X) != "" and al.offer_why(conn, X, A, D) == "no war is in the making")
    check("C1 the player's old path (no `against`) is unchanged",
          al.offer_why(conn, A, X, "") == "no marriage binds your houses")

    # the pact
    check("C2 the consent is sealed with `against`", al.consent(conn, A, X, day, [], against=D))
    con = al.load_state(conn)["consents"].get(al.pair_key(A, X)) or {}
    check("C2 it carries the target and rests on no marriage",
          con.get("against") == D and not con.get("marriage") and con.get("by") == A, str(con))
    al.invalidate()
    check("C2 it holds while the ambition stands (allied, allies_of)",
          al.allied(conn, A, X) and X in al.allies_of(conn, A))
    pa, pd = we.promised_allies(conn, {"ambitions": {A: amb}}, A, D)
    check("C2 promised_allies counts the pact for the attacker, the defender's side is his own allies",
          X in pa and X not in pd, f"{pa} {pd}")
    pa2, _pd2 = we.promised_allies(conn, {}, A, D)
    check("C2 ... and a pact whose ambition the caller's state no longer holds is not promised",
          X not in pa2, f"{pa2}")

    # the quiet lapse
    broken = []
    real_rb = al._record_broken
    al._record_broken = lambda *a, **k: broken.append(a[1:3])
    try:
        set_war({})
        check("C3 the ambition gone with no war: the pact no longer holds",
              not al.allied(conn, A, X))
        st = al.load_state(conn)
        al._prune_dead(conn, st, day)
        check("C3 the monthly prune drops it QUIETLY: no alliance_broken, no broken record",
              al.pair_key(A, X) not in st["consents"] and not broken
              and not [b for b in st["broken"] if b.get("pair") == al.pair_key(A, X)], str(broken))
        # the war that follows keeps it
        al.save_state(conn, st)
        set_war({A: amb})
        al.consent(conn, A, X, day, [], against=D)
        set_war({})
        real_wb = al._war_between
        al._war_between = lambda conn_, top_, against_: (top_, against_) == (A, D)
        al.invalidate()
        try:
            check("C3 the war the ambition became keeps the pact standing",
                  al.allied(conn, A, X))
        finally:
            al._war_between = real_wb
        al.invalidate()
        check("C3 ... and when that war is over it lapses", not al.allied(conn, A, X))
        st = al.load_state(conn)
        al._prune_dead(conn, st, day)
        check("C3 ... quietly again", al.pair_key(A, X) not in st["consents"] and not broken)
        al.save_state(conn, st)
    finally:
        al._record_broken = real_rb

    # a marriage-borne pact is pruned with its deed as before
    ra_cid, rx_cid = ctx.ruler_of(A), ctx.ruler_of(X)
    for x, y in ((ra_cid, rx_cid), (rx_cid, ra_cid)):
        conn.execute("MATCH (x:Character {id: $x}), (y:Character {id: $y}) "
                     "CREATE (x)-[:MARRIED_TO]->(y)", {"x": x, "y": y})
    al.invalidate()
    check("C3 a marriage-borne pact is sealed as ever", al.consent(conn, A, X, day, [ra_cid, rx_cid]))
    for x, y in ((ra_cid, rx_cid), (rx_cid, ra_cid)):
        conn.execute("MATCH (x:Character {id: $x})-[m:MARRIED_TO]->(y:Character {id: $y}) DELETE m",
                     {"x": x, "y": y})
    al.invalidate()
    broken.clear()
    al._record_broken = lambda *a, **k: broken.append(a[1:3])
    try:
        st = al.load_state(conn)
        al._prune_dead(conn, st, day)
    finally:
        al._record_broken = real_rb
    check("C3 ... and when its bond ends the prune still records the break (a deed, as ever)",
          len(broken) == 1, str(broken))
    al.save_state(conn, st)

    # the AI's offer
    set_war({A: dict(amb, stage="host")})
    check("C4 not at the stage 'friends': no war-pact offer",
          al.ai_war_offers(conn, day, al.month_key(day)) == 0)
    set_war({A: amb})
    conn.execute("MATCH (x:Character {id: $x}), (y:Character {id: $y}) "
                 "CREATE (x)-[:IS_RIVAL]->(y)", {"x": rx_, "y": rd_})
    for x, y in ((rx_, rd_), (rd_, rx_)):           # the target's rivals are X alone
        pass
    for other in [r[0] for r in rows(conn, "MATCH (a:Character {id: $a})-[:IS_RIVAL]-(b:Character) "
                                           "RETURN DISTINCT b.id", {"a": rd_}) if r[0] != rx_]:
        for x, y in ((rd_, other), (other, rd_)):
            conn.execute("MATCH (x:Character {id: $x})-[r:IS_RIVAL]->(y:Character {id: $y}) DELETE r",
                         {"x": x, "y": y})
    base_p = al.alliance_p(conn, ra_, rx_, A, X, day)
    war_p = al.alliance_p(conn, ra_, rx_, A, X, day, against=D)
    check("C4 the target's rival shares the foe, and the acceptance rule weighs it (never less)",
          al._foe_of_target(conn, rx_, D) and war_p >= base_p, f"{base_p} -> {war_p}")
    real_h01, real_p, real_foes = al.h01, al.alliance_p, al._foes_of
    al._foes_of = lambda conn_, top_: set()          # no war of the world's own adds a candidate
    al.h01 = lambda key: 0.0 if key.startswith("aiwar|send|") else real_h01(key)
    al.alliance_p = lambda *a, **k: 0.9
    try:
        sent = al.ai_war_offers(conn, day, al.month_key(day))
    finally:
        al.h01, al.alliance_p, al._foes_of = real_h01, real_p, real_foes
    check("C4 at the stage 'friends' he sends one war-pact offer, to the target's rival",
          sent == 1, str(sent))
    check("C4 the lord sought is written into the state's `sought`, for the ambition record",
          al.sought_of(conn, A, D) == [X] and al.sought_of(conn, A, X) == [], str(al.sought_of(conn, A, D)))
    inst = None
    for i in dp.load_state(conn)["instruments"].values():
        if i.get("kind") == "alliance_offer" and (i.get("payload") or {}).get("against") == D:
            inst = i
    check("C4 the offer is an ordinary alliance_offer carrying `against`, no marriage",
          inst is not None and not inst["payload"].get("marriage")
          and inst["from_cid"] == ra_ and inst["to_cid"] == rx_, str(inst))
    if inst:
        al.h01 = lambda key: 0.0
        try:
            al._arrive_offer(conn, inst, day)
        finally:
            al.h01 = real_h01
        al.invalidate()
        con = al.load_state(conn)["consents"].get(al.pair_key(A, X)) or {}
        check("C4 accepted on arrival: a war-pact stands against the target",
              con.get("against") == D and al.allied(conn, A, X), str(con))
        text = al._narrate_alliance_offer(conn, inst)
        check("C4 its narration names the foe (fixed narration, no voice)",
              "against" in text and "bond" not in text, text)
    # the signs fold into the record
    cx = type("C", (), {})()
    cx._judge_state = {"ruler_ai": {"rulers": {A: {"war_signs": {"drill": "hard", "companies": 2,
                                                                  "arms_bought": 4}}}}}
    a2 = dict(amb)
    we._ambition_signs(conn, cx, A, a2, {"chest_goal": 400, "chest_have": 400})
    check("C5 `sought` and `signs` are written onto the ambition: envoys = the lords sought",
          a2["sought"] == [X] and a2["signs"] == {"chest": 1.0, "drill": "hard", "companies": 2,
                                                   "envoys": [X], "arms_bought": 4}, str(a2))
    set_war({})
    st = al.load_state(conn)
    al._prune_dead(conn, st, day)
    check("C5 the sought list is cleared with the ambition", A not in (st.get("sought") or {}))
    al.save_state(conn, st)

    # D: the marriage hook
    from db import matches
    set_war({A: amb})
    ctx = we.WarContext(conn, day)
    seek = matches._ambition_seekers(conn, ctx)
    check("D1 the ruler at the stage 'friends' is the one seeking a house to marry into",
          seek == {ra_: D}, str(seek))
    set_war({A: dict(amb, stage="chest")})
    check("D1 at any other stage nobody seeks", matches._ambition_seekers(conn, ctx) == {})
    set_war({})
    check("D1 with no ambition, nobody seeks", matches._ambition_seekers(conn, ctx) == {})
    set_war({A: amb})
    try:
        n = matches.ai_month(conn, day)
        check("D2 the month's matchmaking runs with a seeker in the order", isinstance(n, int), str(n))
    except Exception as exc:
        check("D2 the month's matchmaking runs with a seeker in the order", False, repr(exc))
    set_war({})


def section_review(conn, d0):
    """Argon's review of P2 (10-26) on the real alliances: a war-pact reaches only the war against
    its own foe, whichever side struck first; the war pass's in-memory ambitions are read, never the
    landing-date cache; a call a lord lets lapse on a war-pact breaks it."""
    print("E  Argon's review: scope, the jump, the lapse")
    import json as _json
    from db import alliances as al
    from db import matches
    from db import war_engine as we
    al.ensure_schema(conn)
    tops = _free_realms(conn, we, al, d0, need=5)
    pid = al.dp.player_id(conn)
    ctx = we.WarContext(conn, d0)
    tops = [t for t in tops if ctx.ruler_of(t) != pid]
    if len(tops) < 4:
        check(f"four independent NPC realms (SKIP: {len(tops)})", True)
        return
    A, D, X, Q = tops[:4]
    day = d0
    for a_ in (A, D, X, Q):                 # no marriage anywhere among them, no old pact
        for b_ in (A, D, X, Q):
            for rel in ("MARRIED_TO", "BETROTHED_TO"):
                conn.execute(f"MATCH (x:Character {{id: $x}})-[m:{rel}]->(y:Character {{id: $y}}) DELETE m",
                             {"x": ctx.ruler_of(a_), "y": ctx.ruler_of(b_)})
    st = al.load_state(conn)
    st["consents"].clear()
    st["calls"].clear()
    al.save_state(conn, st)
    amb = {"target_top": D, "cause": "cb_border_raid", "since": day - 60, "stage": "friends",
           "stage_since": day - 20, "chest_goal_d": 100, "host_goal": 10, "sought": [], "signs": {},
           "why": ["friends"], "ruler": ctx.ruler_of(A), "judged_m": 0, "best_gap": 1.0,
           "progress_m": 0, "patience_m": 12}

    def set_war(ambs):
        we._save_state(conn, {"ambitions": ambs} if ambs else {})
        al.invalidate()

    def war(att, dfn):
        return {"id": f"w_{att}_{dfn}", "status": "raging", "attacker_title": att,
                "defender_title": dfn, "detail": _json.dumps({}), "started_day": day}

    set_war({A: amb})
    check("E1 the war-pact A+X against D is sealed", al.consent(conn, A, X, day, [], against=D))
    # the scope
    wst = {"ambitions": {A: amb}}
    check("E1 it reaches a war upon the foe it was made against",
          al._gate(conn, war(A, D), "attacker", X, ctx)[0] == "")
    code, _t = al._gate(conn, war(A, Q), "attacker", X, ctx)
    check("E1 ... but not A's quarrel with a third realm: no call, so no refusal to break it",
          code == "aim", code)
    code, _t = al._gate(conn, war(Q, A), "defender", X, ctx)
    check("E1 ... nor a third realm's attack upon A", code == "aim", code)
    check("E1 ... and it reaches the war when the target strikes A first",
          al._gate(conn, war(D, A), "defender", X, ctx)[0] == "")
    check("E1 promised_to counts X against D", X in al.promised_to(conn, A, D, wst))
    check("E1 ... and not against Q (a pact made against D promises nothing against Q)",
          X not in al.promised_to(conn, A, Q, wst))
    real_aw = we.active_wars
    we.active_wars = lambda conn_: [war(D, A)]
    try:
        check("E1 _war_between sees the war whichever struck first", al._war_between(conn, A, D)
              and al._war_between(conn, D, A))
    finally:
        we.active_wars = real_aw
    # the jump: the in-memory ambitions, never the landing-date cache
    set_war({})
    check("E2 the saved war state holds no ambition: the pact does not hold", not al.allied(conn, A, X))
    check("E2 ... though the war pass's own in-memory state does (the pass is mid-jump)",
          al.allied(conn, A, X, None, wst))
    check("E2 ... and that answer was not cached for the day",
          not al.allied(conn, A, X) and X not in al.allies_of(conn, A)
          and X in al.allies_of(conn, A, wst))
    set_war({A: amb})
    check("E2 primed true", al.allied(conn, A, X))
    we._save_state(conn, {})                  # the war state moves on, with no invalidate between
    al.on_declare(conn, "w_none", A, Q, day)   # a war between two realms with no pact between them
    check("E2 a declaration drops the day's cache whether or not a pact stood between the belligerents",
          not al.allied(conn, A, X))
    import inspect
    check("E2 matches._pick_pair reads the simulated day it is handed",
          "day" in inspect.signature(matches._pick_pair).parameters)
    # the lapse
    set_war({A: amb})
    al.consent(conn, A, X, day, [], against=D)
    st = al.load_state(conn)
    st["calls"]["call_t1"] = {"id": "call_t1", "war_id": "w_lapse", "side": "attacker",
                              "caller_top": A, "ally_top": X, "inst_id": "", "day": day - 90,
                              "state": "asked", "done_day": day - 90, "ai": False}
    al.save_state(conn, st)
    real_wl = al._war_live
    al._war_live = lambda conn_, wid: war(A, D) if wid == "w_lapse" else None
    try:
        al._sweep_void(conn, day)
    finally:
        al._war_live = real_wl
    st = al.load_state(conn)
    check("E3 a call on a war-pact the lord let lapse breaks the pact: his silence was a refusal",
          st["calls"].get("call_t1", {}).get("state") == "lapsed"
          and al.pair_key(A, X) not in st["consents"]
          and any(b.get("pair") == al.pair_key(A, X) for b in st["broken"]), str(st["broken"][-2:]))
    set_war({})
    st = al.load_state(conn)
    st["consents"].clear()
    st["calls"].clear()
    al.save_state(conn, st)


def main():
    db_path = world_paths.db_file()
    print(f"war_ambition_p2 probe against {db_path}")
    section_pure()
    db = kuzu.Database(db_path)
    conn = kuzu.Connection(db)
    from db import drama_engine, death_engine, finance_engine as fe
    drama_engine.ensure_schema(conn)
    death_engine.ensure_schema(conn)
    fe.ensure_schema(conn)
    fe.ensure_money_scale(conn)
    from db import war_engine as we
    we._configured["done"] = False
    we.configure(conn)
    d0 = today_ord(conn)
    d = datetime.date.fromordinal(d0)
    d = (d.replace(day=1) + datetime.timedelta(days=32)).replace(day=1)
    section_host(conn, fe, d)
    section_pact(conn, d0)
    section_review(conn, d0)
    print(f"\n=== {PASS} passed, {FAIL} failed ===")
    sys.exit(1 if FAIL else 0)


if __name__ == "__main__":
    main()
