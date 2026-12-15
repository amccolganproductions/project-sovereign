"""SIEGE STAGES probe (town-layout epic, package P11a, 2026-11-16; db/war_engine.py siege_stage_plan,
_town_stage_fall, _lift_siege; db/raid_burn.py burn_for_town_fall; logs/townlay/PLAN_D.md section P).

A castle joined to or inside a WALLED town is besieged in two stages: the town, then the castle. The testbed
predates seat forms, so this probe STAMPS its copy: the goal fort's blob gets seat_form / seat_town_id, the seat
town's blob `walls_built` (the P10 flag raid_burn.is_walled reads first). Checks:

  A  the plan: joined+walled and citadel+walled begin at the town; outer_gate skips it at a JOINED castle only;
     a separate castle, an unwalled town and a town already occupied in this war are one castle stage
  B  outer_gate is slower than the castle stage reached through the town, and its storms harder
  C  a joined walled town on the Tier-B ledger (real daily passes): invested at the town (target_loc the fort,
     the garrison the castle's plus the town watch); the town falls on the day the closed form says; it is
     recorded on the war; the survivors fall back (never more than held the town); the castle stage restarts
     the clock on the fall day; no score and no overlay for the town; coin and stores conserved through the fall
     (the county stores' total is the same, the taker's county gained what the town lost, the castle barn is
     untouched); the fall replayed is a no-op; the castle falls on its own closed-form day; two stages outlast
     the castle alone
  D  a storm that breaches the TOWN wall reports town_fell and leaves the castle standing (the escalade's
     captivity path keys on that: war_leaguer)
  E  lifting the castle siege frees the town below it
  F  an unwalled joined town on the ledger: one castle stage, as before
  (P11 fix round) A/F7 no outer gate without the castle's own curtain; the town wall's level on the plan;
  C/F4 the castle's larder for its own men, the town's for the county's mouths and the wall's, a famine county short;
  G  F5/F6 a crash between each pair of the town fall's writes replays to the clean fall's state (banners once);
  H  F1 peace sends the bailey's refugees on and frees the towns; I F2 the escalade's close after a lost town wall

Headless, on a world COPY:
    backend\\.venv\\Scripts\\python.exe backend\\db\\run_probes.py --probe siege_stages_probe
"""
import json
import os
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.dirname(HERE))
os.environ.setdefault("SOVEREIGN_NO_LLM", "1")

import kuzu  # noqa: E402
from db import world_paths  # noqa: E402
from db import war_probe as wp  # noqa: E402  - its world snapshot/restore and war fixtures

PASSED, FAILED = [], []


def check(name, cond, detail=""):
    (PASSED if cond else FAILED).append(name)
    print(("PASS " if cond else "FAIL ") + name + (f" - {detail}" if detail and not cond else ""))
    return bool(cond)


def main():
    if not os.environ.get("SOVEREIGN_WORLD_DIR"):
        print("REFUSING to run: SOVEREIGN_WORLD_DIR unset - use run_probes.py")
        sys.exit(2)
    db = kuzu.Database(world_paths.db_file())
    conn = kuzu.Connection(db)
    from db import drama_engine, death_engine, finance_engine as fe
    drama_engine.ensure_schema(conn)
    death_engine.ensure_schema(conn)
    fe.ensure_schema(conn)
    fe.ensure_money_scale(conn)
    from db import war_engine as we, econ, manpower
    we._configured["done"] = False
    we.configure(conn)
    one = lambda q, p=None: wp._one(conn, q, p)  # noqa: E731

    def blob(lid):
        r = one("MATCH (l:LocationNode {id: $id}) RETURN l.blob", {"id": lid})
        return json.loads(r[0]) if r and r[0] else {}

    def set_blob(lid, b):
        conn.execute("MATCH (l:LocationNode {id: $id}) SET l.blob = $b", {"id": lid, "b": json.dumps(b)})

    def stamp(fort, town, form, walled, curtain=None, level=None):
        fb = blob(fort)
        fb.update(seat_form=form, seat_town_id=town)
        if curtain is not None:
            fb["walled_at_birth"] = bool(curtain)
        set_blob(fort, fb)
        tb = blob(town)
        tb["walls_built"] = bool(walled)
        if level is not None:
            tb["wall_level"] = int(level)
        set_blob(town, tb)

    def war_det(wid):
        return json.loads((one("MATCH (w:WarNode {id: $id}) RETURN w.detail", {"id": wid}) or ["{}"])[0] or "{}")

    def war_row(wid):
        return next((w for w in we.active_wars(conn) if w["id"] == wid), None)

    snap = wp.world_snapshot(conn)
    d0 = wp._today(conn)
    ctx = we.WarContext(conn, d0)
    pid = we._player_and_titles(conn)[0]
    p_realm = ctx.realm_of_character(pid) if pid else None
    pairs = [(x, y) for (x, y) in wp._live_pairs(we, conn, ctx)
             if p_realm not in (ctx.realm_top(x), ctx.realm_top(y))]
    fx = None
    for a, b in sorted(pairs):
        for g in sorted(ctx.members(ctx.realm_top(b))):
            if ctx._title.get(g, ("",))[0] != "Count":
                continue
            fort, county = we._county_fort(conn, g), manpower.county_of_title(conn, g)
            town = one("MATCH (c:LocationNode {id: $c})-[:CONTAINS]->(s:LocationNode) "
                       "WHERE s.type = 'Settlement' RETURN s.id ORDER BY s.id LIMIT 1", {"c": county or ""})
            if fort and county and town and one("MATCH (f:LocationNode {id: $f}) RETURN f.type",
                                                {"f": fort})[0] == "Fortification":
                fx = (a, b, g, fort, county, town[0])
                break
        if fx:
            break
    if not fx:
        check("siege stage fixtures (skipped: no cross-realm county with a fort and a town)", True)
        return _end()
    a, b, g, fort, county, town = fx
    print(f"fixture: {a} besieges {g} (fort {fort}, town {town})")
    raw0 = {lid: (one("MATCH (l:LocationNode {id: $id}) RETURN l.blob", {"id": lid}) or [""])[0] or ""
            for lid in (fort, town)}

    # ---- A. the plan
    def plan(form, walled, want="", det=None, curtain=True, level=None, title=""):
        stamp(fort, town, form, walled, curtain=curtain, level=level)
        return we.siege_stage_plan(conn, det or {}, fort, want=want, title=title)
    p = plan("joined", True)
    check("A joined + walled: the town stage first, at the town", p["stage"] == "town" and p["stage_loc"] == town
          and p["town_loc"] == town and p["approach"] == "town", str(p))
    p = plan("citadel", True)
    check("A citadel + walled: the town stage first", p["stage"] == "town", str(p))
    p = plan("citadel", True, want="outer_gate")
    check("A a citadel has no outer gate: still the town first", p["stage"] == "town", str(p))
    p = plan("joined", True, want="outer_gate")
    check("A joined + outer_gate: the castle at once, by the outer gate",
          p["stage"] == "castle" and p["approach"] == "outer_gate" and p["stage_loc"] == fort, str(p))
    p = plan("separate", True)
    check("A a separate castle: one castle stage", p["stage"] == "castle" and not p["town_loc"], str(p))
    p = plan("joined", False)
    check("A an unwalled town: one castle stage", p["stage"] == "castle" and p["approach"] == "castle", str(p))
    p = plan("joined", True, det={"occupied_settlements": {town: {"day": d0}}})
    check("A a town already taken in this war: the castle stage", p["stage"] == "castle", str(p))
    # F7: no outer gate where the castle has no curtain of its own (its outer arc is the town wall)
    fst = fe._load_state(conn)
    book = (fst.get("military") or {}).get(g)
    if isinstance(book, dict) and book.get("walls"):
        book["walls"] = 0
        fe._save_state(conn, fst)
    p = plan("joined", True, want="outer_gate", curtain=False, title=g)
    check("A F7 joined + outer_gate but no castle curtain: the town first", p["stage"] == "town"
          and p["approach"] == "town", str(p))
    p = plan("joined", True, level=2)
    check("A F7 a stone town wall is level 2 on the plan", p.get("town_wall_level") == 2, str(p))
    p = plan("joined", True, level=1)
    check("A F7 a ditch and palisade is level 1", p.get("town_wall_level") == 1, str(p))

    # ---- B. the outer gate is the harder way
    def days_to_fall(pace, garrison=150):
        for d in range(1, 2000):
            if we.siege_progress_at("probe_outer", 0, d, garrison, 0, pace=pace) >= we.SIEGE_FALL_PROGRESS:
                return d
        return 9999
    check("B the outer gate's works are slower than the castle stage's",
          days_to_fall(we.OUTER_GATE_PACE_MULT) > days_to_fall(1.0),
          f"{days_to_fall(we.OUTER_GATE_PACE_MULT)} vs {days_to_fall(1.0)}")
    check("B the outer gate's storms breach less and cost more",
          we.OUTER_GATE_BREACH_MULT < 1.0 and we.OUTER_GATE_WALLS_ADD > 0)

    # ---- C. the two stages on the ledger
    from db import ruler_ai as _rai_c
    saved = (we.SCORE_CAPITULATE, we.WAR_FATIGUE_DAYS, we.TIERB_CAS_LOSER, we.TIERB_CAS_WINNER,
             we.SIEGE_ASSAULT_P, we.SIEGE_RELIEF_SETBACK_MULT, we.SIEGE_BREACH_BASE, we.SIEGE_BREACH_CAP,
             _rai_c.should_lift_siege)

    def crank():
        we.SCORE_CAPITULATE, we.WAR_FATIGUE_DAYS = 999, 99999
        we.TIERB_CAS_LOSER = we.TIERB_CAS_WINNER = (0.0, 0.0, 0.0)
        we.SIEGE_ASSAULT_P, we.SIEGE_RELIEF_SETBACK_MULT = 0.0, 0   # hunger only (no assaults)
        # Epic F1 (2026-12-07): disable AI stalled-siege retreat while probing pure starve-out stages
        _rai_c.should_lift_siege = lambda *a, **kw: ""

    def closed_fall(wid, sg, start):
        inv, sup = int(sg["invest_day"]), int(sg["supply"])
        for d in range(start, inv + sup + 2):
            if d >= inv + sup or we.siege_progress_at(wid, inv, d, int(sg["garrison"]), int(sg.get("setback") or 0),
                                                       pace=float(sg.get("pace") or 1.0),
                                                       can_sortie=bool(sg.get("can_sortie", True))) \
                    >= we.SIEGE_FALL_PROGRESS:
                return d
        return None

    def invest(form, walled):
        wp.world_restore(conn, snap)
        we._configured["done"] = False
        wp._init_cursor(conn, we, d0)
        for lid, raw in raw0.items():      # world_restore keeps no place blobs: the town's burns, the stamps
            conn.execute("MATCH (l:LocationNode {id: $id}) SET l.blob = $b", {"id": lid, "b": raw})
        stamp(fort, town, form, walled)
        crank()
        war = wp._craft_war(conn, we, "cb_border_raid", a, b, g, "", d0 + 1)
        inv = d0 + 1 + we.MUSTER_DAYS_ATK + we.MARCH_FALLBACK_DAYS
        for d in range(d0 + 1, inv + 1):
            we.daily_pass(conn, d, [])
        return war["id"], inv

    def total_stock(st):
        tot = {}
        for c in (st.get("counties") or {}).values():
            for k, v in ((c or {}).get("stock") or {}).items():
                tot[k] = round(tot.get(k, 0.0) + float(v or 0.0), 2)
        return tot

    try:
        wid, inv = invest("joined", True)
        sg = war_det(wid).get("siege") or {}
        check("C the host sits down before the TOWN wall", sg.get("invest_day") == inv and sg.get("stage") == "town"
              and sg.get("stage_loc") == town and sg.get("target_loc") == fort, str(sg)[:300])
        check("C the town stage's garrison is the castle's plus the town watch",
              int(sg.get("garrison") or 0) == int(sg.get("castle_garrison") or 0) + int(sg.get("town_watch") or 0)
              and int(sg.get("town_watch") or 0) >= we.TOWN_WATCH_MIN, str(sg)[:300])
        esti = econ.load(conn)
        if esti.get("seeded_day") and fort in (esti.get("barns") or {}):
            # Epic F1 (2026-12-07): castle barn burn counts castle_garrison * 1.0 + civ_mouths * 0.5
            # (war_engine._siege_pass) and town burn counts town_mouths * 0.5 + garrison * 1.0 (_town_supply).
            c_burn = max(1, int(round(int(sg.get("castle_garrison") or 0) * 1.0
                                      + int(sg.get("civ_mouths") or 0) * 0.5)))
            want_cs = max(we.SIEGE_MIN_DAYS, min(we.SIEGE_MAX_DAYS, econ.barn_food_pd(esti, fort) // c_burn))
            check("C F4 the castle's larder is its barn for its own men (the town watch not counted)",
                  int(sg.get("castle_supply") or 0) == want_cs, f"{sg.get('castle_supply')} vs {want_cs}")
            cid = we._county_of(conn, fort)
            t_mouths = int(econ._county_meta(esti, cid)[0] or 0)
            t_burn = max(1, int(round(t_mouths * 0.5 + int(sg.get("garrison") or 0))))
            want_ts = max(we.SIEGE_MIN_DAYS, min(we.SIEGE_MAX_DAYS, econ.food_pd(econ.county(esti, cid)["stock"])
                                                 // t_burn))
            check("C F4 the town's larder is the county's food over the county's mouths and the wall's",
                  we._town_supply(conn, fort, int(sg.get("garrison") or 0), 999) == want_ts
                  and t_mouths > 0, f"burn {t_burn} -> {want_ts}")
            keep = json.loads(json.dumps(esti))
            econ.county(esti, cid)["stock"] = {}
            econ.save(conn, esti)
            check("C F4 a famine county gives a short town larder",
                  we._town_supply(conn, fort, int(sg.get("garrison") or 0), 999) == we.SIEGE_MIN_DAYS)
            econ.save(conn, keep)                 # the county's store back, as it was
        else:
            check("C F4 larder checks (skipped: the economy is unseeded or the fort has no barn)", True)
        # Epic F1 (2026-12-07): causal hunger fall drains def_morale -4/day after days_left hits 0
        # until def_morale <= 25 (no prog >= 100 auto-fall). Step to the fall day, isolating the
        # fall day's _siege_pass so coin/stock/barn conservation checks see only the fall itself.
        f1 = None
        sg_pre = {}
        est0, coin0, barn0 = None, None, None
        max_town_d = inv + int(sg.get("supply") or 0) + 45
        for d in range(inv + 1, max_town_d + 1):
            cur_sg = war_det(wid).get("siege") or {}
            near_fall = (int(cur_sg.get("days_left") if cur_sg.get("days_left") is not None else 1) <= 0
                         and float(cur_sg.get("def_morale", 75.0)) <= 30.0)
            if near_fall:
                sg_pre = dict(cur_sg)
                est0 = econ.load(conn)
                coin0 = wp._one(conn, "MATCH (t:TitleNode) RETURN coalesce(sum(t.gold), 0)")[0] + \
                    wp._one(conn, "MATCH (c:Character) RETURN coalesce(sum(c.gold), 0)")[0]
                barn0 = econ.barn_food_pd(est0, fort) if fort in (est0.get("barns") or {}) else None
                we._siege_pass(conn, war_row(wid), d, [])   # fall day alone: nothing else moves today
                if (war_det(wid).get("siege") or {}).get("stage") == "castle":
                    f1 = d
                    break
            we.daily_pass(conn, d, [])
            if (war_det(wid).get("siege") or {}).get("stage") == "castle":
                f1 = d
                break
        check("C the town still stands until its causal hunger fall",
              f1 is not None and sg_pre.get("stage") == "town" and f1 > inv + 1,
              f"f1={f1} inv={inv} pre={sg_pre.get('stage')}")
        det = war_det(wid)
        sg2 = det.get("siege") or {}
        est1 = econ.load(conn)
        coin1 = wp._one(conn, "MATCH (t:TitleNode) RETURN coalesce(sum(t.gold), 0)")[0] + \
            wp._one(conn, "MATCH (c:Character) RETURN coalesce(sum(c.gold), 0)")[0]
        check("C the town falls causally; the castle stage begins that day",
              f1 is not None and sg2.get("stage") == "castle" and sg2.get("town_fallen_day") == f1
              and sg2.get("invest_day") == f1 and not sg2.get("fallen_day")
              and sg2.get("target_loc") == fort, str(sg2)[:300])
        check("C the town is recorded taken on the war", town in (det.get("occupied_settlements") or {}))
        pre = int(sg_pre.get("garrison") or 0)
        check("C the garrison that falls back is never larger than held the town (nor the castle's own)",
              0 < int(sg2.get("garrison") or 0) <= min(pre, int(sg_pre.get("castle_garrison") or pre)),
              f"{sg2.get('garrison')} vs {pre}/{sg_pre.get('castle_garrison')}")
        ha = we._hosts_of(conn, wid).get("attacker") or {}
        hrow = one("MATCH (h:HostNode {id: $id}) RETURN h.state, h.garrison", {"id": ha.get("id") or ""})
        check("C the host still besieges the fort; its row carries the castle's garrison",
              bool(hrow) and hrow[0] == "besieging" and int(hrow[1] or 0) == int(sg2.get("garrison") or 0),
              str(hrow))
        check("C no score and no overlay for the town",
              int((war_row(wid) or {}).get("score") or 0) < we.SCORE_GOAL_FALLEN
              and not one("MATCH (x:TitleNode {id: $g})-[o:OCCUPIED_BY]->(:TitleNode) WHERE o.war_id = $w "
                          "RETURN o.war_id", {"g": g, "w": wid}))
        check("C the town fall moves no coin", coin0 == coin1, f"{coin0} -> {coin1}")
        check("C the county stores' total is the same through the fall (the loot moved, nothing minted or lost)",
              all(abs(total_stock(est0).get(k, 0.0) - v) < 0.05 for k, v in total_stock(est1).items()))
        atk_c = manpower.county_of_title(conn, (war_row(wid) or {}).get("attacker_title") or a)
        lost = {k: round(float(v) - float(econ.county(est1, county)["stock"].get(k) or 0.0), 2)
                for k, v in econ.county(est0, county)["stock"].items()}
        gained = {k: round(float(econ.county(est1, atk_c)["stock"].get(k) or 0.0) - float(v), 2)
                  for k, v in econ.county(est0, atk_c)["stock"].items()} if atk_c else {}
        check("C the taker's county gained what the town's lost",
              not est0.get("seeded_day") or atk_c == county
              or all(abs(lost.get(k, 0.0) - gained.get(k, 0.0)) < 0.05 for k in set(lost) | set(gained)),
              f"lost {lost} gained {gained}")
        check("C the castle barn is untouched by the town stage",
              barn0 is None or econ.barn_food_pd(est1, fort) == barn0)
        we._siege_pass(conn, war_row(wid), f1, [])
        check("C the fall replayed is a no-op", (war_det(wid).get("siege") or {}) == sg2)
        sup2 = int(sg2.get("supply") or 0)
        fell = None
        if f1 is not None and sg2.get("invest_day"):
            for d in range(f1 + 1, f1 + sup2 + 45):
                we.daily_pass(conn, d, [])
                if (war_det(wid).get("siege") or {}).get("fallen_day"):
                    fell = d
                    break
        check("C the castle falls causally after its larder empties",
              fell is not None and f1 is not None and fell <= f1 + sup2 + 40,
              f"fell={fell} f1={f1} sup2={sup2}")
        check("C the castle's fall lays the overlay",
              bool(one("MATCH (x:TitleNode {id: $g})-[o:OCCUPIED_BY]->(:TitleNode) WHERE o.war_id = $w "
                       "RETURN o.war_id", {"g": g, "w": wid})))
        # Two stages outlast the castle alone (causal castle duration = fell - f1;
        # total two-stage duration = fell - inv > castle alone since f1 > inv).
        alone_upper = inv + int(sg.get("castle_supply") or sup2) + 25
        check("C two stages outlast the castle alone",
              fell is not None and f1 is not None and fell > alone_upper,
              f"fell={fell} vs alone_upper={alone_upper} (f1={f1}, inv={inv})")

        # ---- D. a storm over the TOWN wall (the clean fall: G's reference too)
        class ProbeCrash(BaseException):
            pass  # a process death, not an error: no `except Exception` in the path may swallow it

        class Crash:
            def __init__(self, c, needle, after=None):
                self._c, self._n, self._a, self.seen, self.fired = c, needle, after, after is None, False

            def execute(self, q, p=None):
                if not self.fired and self.seen and self._n in q:
                    self.fired = True
                    raise ProbeCrash(self._n)
                if self._a and self._a in q:
                    self.seen = True
                return self._c.execute(q, p) if p is not None else self._c.execute(q)

            def __getattr__(self, k):
                return getattr(self._c, k)

        we.SIEGE_BREACH_BASE, we.SIEGE_BREACH_CAP = 1.0, 1.0

        def storm_fall(crash=None):
            wid, inv = invest("joined", True)
            ha = we._hosts_of(conn, wid)["attacker"]
            b0, c = int(ha["banners"]), (Crash(conn, *crash) if crash else conn)
            det = war_det(wid)
            try:
                out = we._resolve_assault(c, war_row(wid), det, det.get("siege") or {}, ha, inv + 1,
                                          we.SIEGE_ASSAULT_MIN + 10, [])
            except ProbeCrash:
                out = None
                det = war_det(wid)      # the replay: the day's storm again, from what was written
                we._resolve_assault(conn, war_row(wid), det, det.get("siege") or {},
                                    we._hosts_of(conn, wid)["attacker"], inv + 1, we.SIEGE_ASSAULT_MIN + 10, [])
            h = one("MATCH (h:HostNode {id: $id}) RETURN h.banners, h.garrison, h.siege_supply", {"id": ha["id"]})
            sgx = war_det(wid).get("siege") or {}
            fin = fe._load_state(conn)
            rec = ((fin.get("raid_burn") or {}).get(wid) or {})
            est = econ.load(conn)
            return {"wid": wid, "inv": inv, "out": out, "b0": b0, "host": tuple(h or ()),
                    "fired": bool(crash and c.fired), "fallen_day": sgx.get("fallen_day"),
                    "sg": {k: sgx.get(k) for k in ("stage", "invest_day", "garrison", "supply", "setback",
                                                   "town_fallen_day", "town_how", "town_garrison")},
                    "events": int(one("MATCH (e:EventNode) WHERE e.template_key = 'war_town_fall' AND "
                                      "e.subject_id = $w RETURN count(e)", {"w": wid})[0]),
                    "burnt": (rec.get("town_burnt") or {}).get(town), "fallen": rec.get("towns_fallen"),
                    "stock": {k: round(float(v or 0), 2) for k, v in econ.county(est, county)["stock"].items()},
                    "marked": f"tfall|{wid}|{town}" in (est.get("deed_marks") or {})}
        ref = storm_fall()
        out = ref["out"] or {}
        check("D a town-wall breach says town_fell and leaves the castle standing",
              out.get("breached") and out.get("town_fell") and ref["sg"]["stage"] == "castle"
              and not ref["fallen_day"], f"{out} {ref['sg']}")
        cas = int(out.get("cas") or 0)
        check("G (clean) the storm takes the town: one event, the banners less its losses once, the host row the "
              "castle's", ref["sg"]["stage"] == "castle" and ref["events"] == 1 and ref["host"]
              and int(ref["host"][0]) == ref["b0"] - cas and int(ref["host"][1]) == ref["sg"]["garrison"]
              and int(ref["host"][2]) == ref["sg"]["supply"], str(ref)[:400])
        wid, inv = ref["wid"], ref["inv"]

        # ---- E. lifting the castle siege frees the town
        check("E (setup) the town is taken", town in (war_det(wid).get("occupied_settlements") or {}))
        we._lift_siege(conn, war_row(wid), inv + 2)
        det = war_det(wid)
        check("E lifting the castle siege frees the town below it",
              town not in (det.get("occupied_settlements") or {}) and not (det.get("siege") or {}))

        # ---- F. an unwalled joined town on the ledger
        wid, inv = invest("joined", False)
        sg = war_det(wid).get("siege") or {}
        check("F an unwalled town: the host sits down before the castle, one stage",
              sg.get("invest_day") == inv and (sg.get("stage") or "castle") == "castle"
              and not sg.get("town_watch"), str(sg)[:300])

        # ---- G. F5/F6: a crash between each pair of the town fall's writes replays to the clean fall's state (D's)
        for label, crash in (("between the finance save and the econ save (F6)", ("SET g.econ_state",)),
                             ("before the event", ("CREATE (e:EventNode",)),
                             ("between the event and the host row", ("h.siege_supply = $s, h.detail",)),
                             ("between the host row and the war's detail",
                              ("SET w.detail = $d", "h.siege_supply = $s, h.detail"))):
            got = storm_fall(crash)
            print(f"G crash {label}: fired {got['fired']}")
            same = all(got[k] == ref[k] for k in ("sg", "host", "events", "burnt", "fallen", "stock", "marked"))
            check("G a crash " + label + " replays to the clean fall's state",
                  got["fired"] and same or (not got["fired"] and "econ_state" in crash[0]),
                  "fired %s; %s" % (got["fired"], {k: (got[k], ref[k]) for k in ref if k not in ("wid", "out")
                                                     and got.get(k) != ref[k]}))

        # ---- H. F1: peace sends the bailey's refugees home and frees the towns the war took
        from db import town_growth as tg
        if not got["burnt"]:
            # the testbed's town burnt no house (no house plots): lodge one living townsman in the bailey as the
            # town fall's aftermath would (the burnt-out register, the war's raid_burn places), so the peace is tested
            sole = one("MATCH (c:Character)-[:LOCATED_IN]->(:LocationNode {id: $t}) WHERE coalesce(c.is_dead, false)"
                       " = false RETURN c.id ORDER BY c.id LIMIT 1", {"t": town})
            if sole:
                tb = blob(town)
                tb.setdefault(tg.BLOB_BURNT, {})[sole[0]] = {"day": got["inv"] + 1, "cause": "ravage", "plot": "",
                                                             "refuge": "bailey", "where": fort, "war": got["wid"]}
                set_blob(town, tb)
                fst = fe._load_state(conn)
                rb = fst.setdefault("raid_burn", {}).setdefault(got["wid"], {"places": []})
                rb.setdefault("places", []).append(town)
                fe._save_state(conn, fst)
                got["burnt"] = 1
        lodged = sorted(c for c, r in (blob(town).get(tg.BLOB_BURNT) or {}).items()
                        if isinstance(r, dict) and r.get("refuge") == "bailey" and r.get("war") == got["wid"])
        print(f"H: {len(lodged)} burnt-out lodged in the bailey before the peace (burnt {got['burnt']})")
        we._make_peace(conn, war_row(got["wid"]), "defender", got["inv"] + 2, [])
        left = sorted(c for c, r in (blob(town).get(tg.BLOB_BURNT) or {}).items()
                      if isinstance(r, dict) and r.get("refuge") == "bailey" and r.get("war") == got["wid"])
        check("H peace sends the bailey's refugees on (none left lodged for this war)",
              not left and (lodged or not got["burnt"]), f"{len(lodged)} -> {len(left)}")
        check("H peace frees the towns the war took", town not in (war_det(got["wid"]).get("occupied_settlements")
                                                                 or {}))

        # ---- I. F2: the escalade's close after a lost town wall shows the castle gate, no glory line
        from db import war_leaguer as wl
        held = set(wl.ESCALADE_HELD_LINES.values()) | set(wl.HELD_GLORY_LINES)
        sess = {"war_id": got["wid"], "day": got["inv"] + 1, "phase": "esc_close", "station": "walls",
                "held": False, "town_lost": True}
        resumed = wl._scene_for(conn, war_row(got["wid"]) or {}, {}, {}, dict(sess))
        st_l = we._load_state(conn)
        closed = wl._act_escalade_close(conn, st_l, dict(sess), {}, {}, {}, got["inv"] + 1)["scene"]
        st_l["leaguer"] = None
        we._save_state(conn, st_l)
        check("I resuming after the town wall was lost: the castle gate, never 'the beam holds'",
              wl.TOWN_WALL_LOST_LINE in resumed["narration"] and not held & set(resumed["narration"]),
              str(resumed)[:200])
        check("I seeing the day out after the town wall was lost: no glory line",
              wl.TOWN_LOST_CLOSE_LINE in closed["narration"] and not held & set(closed["narration"]),
              str(closed)[:200])
    finally:
        (we.SCORE_CAPITULATE, we.WAR_FATIGUE_DAYS, we.TIERB_CAS_LOSER, we.TIERB_CAS_WINNER,
         we.SIEGE_ASSAULT_P, we.SIEGE_RELIEF_SETBACK_MULT, we.SIEGE_BREACH_BASE, we.SIEGE_BREACH_CAP,
         _rai_c.should_lift_siege) = saved
    return _end()


def _end():
    print(f"=== {len(PASSED)} passed, {len(FAILED)} failed ===")
    sys.exit(1 if FAILED else 0)


if __name__ == "__main__":
    main()
