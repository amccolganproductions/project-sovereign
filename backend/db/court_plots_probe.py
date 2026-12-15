"""
court_plots_probe.py - OFF-SCREEN COURT PLOTS (Epic C, phase C4 part 4, offline mechanics).

Every fixture is built here (a fresh world is calm: no grievances, no plots):
souls are minted into a real off-screen court, grudges / rivalries / heirs are set as
real edges, the real engines (db/court_plots.py, db/court_plot_outcomes.py and everything
they call) do the work. Each section runs on its OWN pristine world copy.

To keep a section independent of the other ~99 courts, `only_courts()` narrows the
weekday schedule (cp.court_weekday) to the courts under test; the dice, the motive, the
step and the outcomes are the engine's own.

  A. MOTIVE & WILLED PLOT: a calm pair starts nothing, traits alone start nothing,
     an ambitious rival heir is willed into a plt_ kill plot on the court's weekday
     (leader edge, plot_begun deed, c4 marker, ripe in three weeks), the conscience
     and the Compassionate brake bite, the job-fit recruit joins and the plot's
     strength rises.
  B. RECRUIT / SUPPORTER DUAL EFFECT & THE SPYMASTER'S WATCH: each extra mouth raises
     strength AND the court's leak odds; a spymaster at home and outside the plot
     exposes more plots than an absent one; one inside the plot is no watch.
  C. CATCH-UP EQUIVALENCE: N single daily passes == one N-day jump (plots, states,
     members, deeds, dead, withheld dues), on two world copies; the held fin_state is
     put to the test with a pressure that a dues strike lifts across 35.
  D. THE REAL OUTCOMES for every (kind, aim): poison (condition, treatable by the
     court physician, withheld by a physician in the plot), blade ('struck' BEFORE
     the fight, then succeeded / failed, death via death_engine), council (dismiss +
     appoint), dues (C2's withheld-dues store counts it), slander (a true deed told to
     court talkers / a planted rumour), skim (coin conserved to the penny).
  E. EXPOSURE: the ruler learns the deeds and dungeon.npc_ruler_counterplay acts;
     a vassal's plot against his NPC liege is answered by the LIEGE.
  F. THE PLAYER: no lethal plot at him by rule; dues / slander only, from a distant
     vassal in his own castle; no plot stepped in the fort he stands in or his keep;
     nothing written onto him except by word; Speed of Word gates the death news.
  G. KUZU LAW 10: no NULL string column on PlotNode, Deed, LedgerNode, CaseNode.

Run through the runner:
    backend\\.venv\\Scripts\\python.exe backend\\db\\run_probes.py --probe court_plots_probe
"""
import datetime
import json
import os
import sys
import tempfile

_HERE = os.path.dirname(os.path.abspath(__file__))
_BACKEND = os.path.dirname(_HERE)
if _BACKEND not in sys.path:
    sys.path.insert(0, _BACKEND)

if not os.environ.get("SOVEREIGN_WORLD_DIR"):
    print("REFUSING to run: SOVEREIGN_WORLD_DIR unset - use run_probes.py "
          "(the live world must never be opened by a probe).")
    sys.exit(2)
os.environ.setdefault("SOVEREIGN_NO_LLM", "1")
os.environ.setdefault("SOVEREIGN_ACCOST_P", "0")
os.environ.setdefault("SOVEREIGN_INTRO_DONE", "1")

PASSED, FAILED = [], []


def check(name, cond, detail=""):
    (PASSED if cond else FAILED).append(name)
    print(("PASS " if cond else "FAIL ") + name
          + (f" - {detail}" if detail and not cond else ""), flush=True)


def note(msg):
    print("NOTE " + msg, flush=True)


from db import probe_harness as ph                       # noqa: E402
from db.placeholder_generator import insert_placeholder_char   # noqa: E402

WORK = os.environ.get("SOVEREIGN_PROBE_WORK_DIR") or None
_rows = ph.rows


def _one(conn, q, p=None):
    r = _rows(conn, q, p)
    return r[0] if r else None


def _set_opinion(conn, a, b, score):
    conn.execute("MATCH (x:Character {id: $a})-[r:OPINION_OF]->(y:Character {id: $b}) DELETE r",
                 {"a": a, "b": b})
    conn.execute("MATCH (x:Character {id: $a}), (y:Character {id: $b}) "
                 "CREATE (x)-[:OPINION_OF {score: $s}]->(y)", {"a": a, "b": b, "s": int(score)})


def _link(conn, a, b, rel):
    conn.execute(f"MATCH (x:Character {{id: $a}}), (y:Character {{id: $b}}) "
                 f"CREATE (x)-[:{rel}]->(y)", {"a": a, "b": b})


class World:
    """A pristine world copy with a fixture factory."""

    def __init__(self, tag):
        self.tag = tag
        self.work = tempfile.mkdtemp(prefix=f"cplots_{tag}_", dir=WORK)
        src = ph.resolve_src_db(_BACKEND)
        self.db, self.conn = ph.open_world(ph.fresh_world(self.work, src, tag))
        self.n = 0
        from db import (court_plots, court_plot_outcomes, deeds, plots, conditions,
                        dungeon, finance_engine, officer_missions)
        self.cp, self.out = court_plots, court_plot_outcomes
        self.plots, self.deeds = plots, deeds
        court_plots.configure(self.conn)
        deeds.ensure_schema(self.conn)
        plots.ensure_schema(self.conn)
        conditions.configure(self.conn)
        dungeon.ensure_schema(self.conn)
        g = _one(self.conn, "MATCH (g:GameState) RETURN g.current_date")[0]
        self.d0 = g.toordinal()
        self.year = g.year
        self.player = _one(self.conn, "MATCH (c:Character) WHERE 'Player' IN c.roles "
                                      "RETURN c.id ORDER BY c.id LIMIT 1")[0]
        self._wd = court_plots.court_weekday

    def close(self):
        self.cp.court_weekday = self._wd
        ph.close_world(self.db, self.conn)

    # ---- scheduling -------------------------------------------------------
    def only_courts(self, *courts):
        keep = set(courts)
        real = self._wd
        self.cp.court_weekday = lambda c: real(c) if c in keep else 99

    def weekday(self, court):
        return self._wd(court)

    def next_day(self, court, after):
        """First day >= after on which `court` steps."""
        wd = self._wd(court)
        d = int(after)
        while d % 7 != wd:
            d += 1
        return d

    def run(self, d_from, d_to, single=True):
        """Advance the court engine over d_from..d_to inclusive."""
        self.cp.seed_state(self.conn, d_from - 1)
        if single:
            tot = {}
            for d in range(d_from, d_to + 1):
                r = self.cp.daily_pass(self.conn, d)
                for k, v in r.items():
                    tot[k] = tot.get(k, 0) + v
            return tot
        return self.cp.daily_pass(self.conn, d_to)

    # ---- the world --------------------------------------------------------
    def pick_court(self, *, avoid=(), need_spy=True):
        cp = self.cp
        from db import officer_missions as om
        w = cp._world_rulers(self.conn)
        _pl, ex = cp.excluded_forts(self.conn)
        for court, ruler in sorted(w["court_ruler"].items()):
            ri = w["rulers"][ruler]
            if ri["player"] or court in ex or court in avoid:
                continue
            lg = w["liege_of"].get(ruler, "")
            if not lg or lg == self.player or (w["rulers"].get(lg) or {}).get("player"):
                continue
            if need_spy and not om.seat_holder(self.conn, ruler, "spymaster"):
                continue
            return court, ruler, w
        return "", "", w

    def snap(self, court, day):
        cp = self.cp
        from db import finance_engine as fe, plots
        w = cp._world_rulers(self.conn)
        ruler = w["court_ruler"][court]
        ri = w["rulers"][ruler]
        courts = {court: {"court_id": court, "ruler": ruler, "liege": w["liege_of"].get(ruler, ""),
                          "top_tid": ri["top_tid"], "gold": ri["gold"], "county_id": ""}}
        act = [p for p in plots.plots_at_court(self.conn, court) if cp.is_c4_plot(p)]
        mem = plots.members_bulk(self.conn, [p["id"] for p in act]) if act else {}
        s = cp._load_snap(self.conn, w, courts, day, act, mem, fe._load_state(self.conn))
        s.courts = courts
        return s

    # ---- souls ------------------------------------------------------------
    def soul(self, tag, court, *, noble=True, traits=(), hidden=(), roles=None, council_of="",
             intrigue=None, martial=None, learning=None, diplomacy=None, values=(), age=30,
             gender="Male", health=None, gold=None, locate=True):
        self.n += 1
        cid = f"cpp_{tag}_{self.n}"
        c = self.conn
        insert_placeholder_char(c, cid, f"Probe {tag}{self.n}",
                                datetime.date(self.year - age, 4, 12), gender, is_noble=noble,
                                roles=list(roles) if roles else (["Noble"] if noble else ["Servant"]),
                                visible_traits=list(traits), hidden_traits=list(hidden))
        c.execute("MATCH (x:Character {id: $c}) SET x.home_id = $h", {"c": cid, "h": court})
        if council_of:
            c.execute("MATCH (x:Character {id: $c}) SET x.council_of = $o", {"c": cid, "o": council_of})
        if values:
            c.execute("MATCH (x:Character {id: $c}) SET x.values = $v", {"c": cid, "v": list(values)})
        for col, v in (("intrigue", intrigue), ("martial", martial), ("learning", learning),
                       ("diplomacy", diplomacy)):
            if v is not None:
                c.execute(f"MATCH (x:Character {{id: $c}}) SET x.{col} = $v", {"c": cid, "v": int(v)})
        if health is not None:
            c.execute("MATCH (x:Character {id: $c}) SET x.health = $v", {"c": cid, "v": int(health)})
        if gold is not None:
            c.execute("MATCH (x:Character {id: $c}) SET x.gold = $v", {"c": cid, "v": int(gold)})
        if locate:
            c.execute("MATCH (x:Character {id: $c}), (l:LocationNode {id: $l}) "
                      "CREATE (x)-[:LOCATED_IN]->(l)", {"c": cid, "l": court})
        return cid

    def set_skill(self, cid, **kw):
        for col, v in kw.items():
            self.conn.execute(f"MATCH (x:Character {{id: $c}}) SET x.{col} = $v", {"c": cid, "v": int(v)})

    def heir(self, cid, tid, line=1):
        self.conn.execute("MATCH (x:Character {id: $c}), (t:TitleNode {id: $t}) "
                          "CREATE (x)-[:HEIR_TO {line_of_succession: $l}]->(t)",
                          {"c": cid, "t": tid, "l": int(line)})

    def rival(self, a, b):
        _link(self.conn, a, b, "IS_RIVAL")

    def friend(self, a, b):
        _link(self.conn, a, b, "IS_FRIEND")

    def mkplot(self, kind, aim, leader, target, court, *, members=(), strength=95, secrecy=70,
               state="ripe", started=None, ripe=None, extra=None):
        d = self.d0
        started = int(started if started is not None else (d - 40) * 1440 + 800)
        ripe = int(ripe if ripe is not None else started + 21 * 1440)
        det = {"c4_plot": True, "origin": "court_plot", "motive": "rival"}
        det.update(extra or {})
        pid = self.plots.create_plot(self.conn, kind=kind, aim=aim, leader_id=leader, target_id=target,
                                     court_id=court, started_min=started, ripe_min=ripe,
                                     strength=strength, secrecy=secrecy, detail=det,
                                     state=state, place_id=court, record_deed=True)
        for (cid, role, job) in members:
            self.plots.add_member(self.conn, pid, cid, role, job=job, since_min=started + 60,
                                  place_id=court)
        return pid

    def ctx(self, court, ruler, watch=0, w=None):
        cp = self.cp
        w = w or cp._world_rulers(self.conn)
        ri = w["rulers"].get(ruler) or {}
        county = cp._fort_county(self.conn, [court]).get(court, "")
        return {"court_id": court, "county_id": county, "ruler_cid": ruler,
                "ruler_top_tid": ri.get("top_tid", ""), "watch": int(watch)}

    def plot(self, pid):
        return self.plots.get_plot(self.conn, pid)

    def members(self, pid):
        return self.plots.members_of(self.conn, pid)

    def dead(self, cid):
        r = _one(self.conn, "MATCH (c:Character {id: $c}) RETURN coalesce(c.is_dead, false)", {"c": cid})
        return bool(r and r[0])

    def knows(self, cid, deed_id):
        r = _one(self.conn, "MATCH (c:Character {id: $c})-[:KNOWS_DEED]->(d:Deed {id: $d}) RETURN d.id",
                 {"c": cid, "d": deed_id})
        return r is not None

    def deed(self, deed_id):
        return self.deeds.get(self.conn, deed_id)

    def prisoner(self, cid):
        from db import dungeon
        try:
            return bool(dungeon.edge_of(self.conn, cid))
        except Exception:
            return False

    def poison_of(self, cid):
        from db import conditions
        for t in conditions.conditions_of(self.conn, cid):
            c = t.get("cond") or {}
            if c.get("kind") == "poison":
                return c
        return None

    def chest(self, tid):
        from db import purse
        return int(purse.balance(self.conn, ("title", tid)))

    def gold_total(self):
        a = _one(self.conn, "MATCH (c:Character) RETURN sum(coalesce(c.gold, 0))")[0] or 0
        b = _one(self.conn, "MATCH (t:TitleNode) RETURN sum(coalesce(t.gold, 0))")[0] or 0
        return int(a) + int(b)


def seat_target(w, ruler):
    """A sitting councillor of the ruler (the real one) - the target of a council plot."""
    from db import council_engine, officer_missions as om
    for seat in council_engine.SEATS:
        h = om.seat_holder(w.conn, ruler, seat)
        if h:
            return seat, h
    return "", ""


# ======================================================================================
# A. MOTIVE & THE WILLED PLOT
# ======================================================================================
def section_a():
    print("\nA. motive and the willed plot", flush=True)
    w = World("a")
    cp = w.cp
    try:
        court, ruler, wd = w.pick_court()
        check("A.0 an off-screen NPC court with a ruler, his liege and a spymaster",
              bool(court and ruler), f"{court} {ruler}")
        if not court:
            return
        top = wd["rulers"][ruler]["top_tid"]
        w.only_courts(court)
        d0 = w.d0

        # ---- a calm pair and a traits-only schemer start NOTHING -----------------
        q1 = w.soul("q1", court, traits=("Content", "Honest"))
        q2 = w.soul("q2", court, traits=("Content",))
        w.friend(q1, q2)
        w.friend(q2, q1)
        tr = w.soul("tr", court, traits=("Schemer", "Murderer", "Deceitful", "Sadistic"))
        s = w.snap(court, d0)
        tier = list(s.courts[court]["tier"])
        check("A.1 the fixture souls sit in the court's scored cast", {q1, q2, tr} <= set(tier), str(tier))
        calm = [cp.motive_score(s, a, b, court)[0] for a in (q1, q2) for b in tier if b != a]
        check("A.2 two friendly, content courtiers have no motive against anyone (< MOTIVE_THRESHOLD)",
              max(calm) < cp.MOTIVE_THRESHOLD, str(calm))
        loud = [cp.motive_score(s, tr, b, court) for b in tier if b != tr]
        check("A.3 traits ALONE never make a motive: Schemer+Murderer+Sadistic with no grievance scores 0 "
              "(the structural floor, GRIEVANCE_FLOOR, comes first)",
              max(x[0] for x in loud) < cp.MOTIVE_THRESHOLD, str([x for x in loud if x[0]][:3]))
        # the die made CERTAIN, so only the motive can hold a plot back
        keep = (cp.P_START_BASE, cp.P_START_MAX)
        cp.P_START_BASE, cp.P_START_MAX = 9.0, 1.0
        try:
            d = w.next_day(court, d0)
            w.run(d, d + 12 * 7)
        finally:
            cp.P_START_BASE, cp.P_START_MAX = keep
        led = w.plots.plots_of(w.conn, q1, roles=("leader",), active_only=False) \
            + w.plots.plots_of(w.conn, q2, roles=("leader",), active_only=False) \
            + w.plots.plots_of(w.conn, tr, roles=("leader",), active_only=False)
        aimed = [p for c in (q1, q2, tr) for p in w.plots.plots_targeting(w.conn, c, active_only=False)]
        check("A.4 twelve weeks with the die made certain: the calm pair and the traits-only schemer lead no "
              "plot and are the target of none", not led and not aimed, f"led={led} aimed={aimed}")

        # ---- a rival, blocked, ambitious heir is WILLED into a kill plot ------------
        day = w.next_day(court, d0 + 12 * 7 + 7)
        heir = w.soul("heir", court, traits=("Ambitious", "Schemer"), intrigue=14, martial=4)
        w.heir(heir, top, 1)
        w.rival(heir, ruler)
        cook = w.soul("cook", court, noble=False, roles=["Cook"], traits=("Deceitful",), intrigue=6)
        _set_opinion(w.conn, cook, ruler, -70)
        s = w.snap(court, day)
        sc, why = cp.motive_score(s, heir, ruler, court)
        check("A.5 the blocked rival heir's motive is built from real facts and clears the kill gate",
              sc >= cp.KILL_SCORE_GATE and why.get("rival") == 26 and why.get("blocked_heir") == 34,
              f"{sc} {why}")
        pick = cp.pick_plot_kind_and_aim(s, heir, ruler, court, sc, why)
        check("A.6 ... and picks a kill by poison (the intriguer, not the soldier)", pick == ("kill", "poison"),
              str(pick))

        found, started_day = "", 0
        w.cp.seed_state(w.conn, day - 1)
        for k in range(0, 30 * 7):
            dd = day + k
            w.cp.daily_pass(w.conn, dd)
            led = w.plots.plots_of(w.conn, heir, roles=("leader",), active_only=False)
            if led:
                found, started_day = led[0]["id"], dd
                break
        check("A.7 on the court's weekday the willed plot is begun (a plt_ PlotNode)",
              found.startswith("plt_"), f"none in 30 weeks (score {sc})")
        if not found:
            return
        note(f"A: the heir's plot began on day +{started_day - day} (natural dice, p<=0.45 a week)")
        p = w.plot(found)
        det = p.get("detail_obj") or {}
        mem = {m["cid"]: m for m in w.members(found)}
        check("A.8 kill/poison against the ruler, brewing, carrying the c4 marker and its motive",
              (p["kind"], p["aim"], p["target_id"], p["state"]) == ("kill", "poison", ruler, "brewing")
              and det.get("c4_plot") is True and bool(det.get("motive")), str(p))
        check("A.9 ripe not before three weeks (RIPE_MINUTES)",
              p["ripe_min"] - p["started_min"] == cp.RIPE_MINUTES, f"{p['ripe_min']} {p['started_min']}")
        check("A.10 the leader is IN_PLOT as leader and carries the secret plot_begun deed (plot_begun, "
              "learned by him alone)",
              mem.get(heir, {}).get("role") == "leader" and w.knows(heir, f"deed_plot_begun_{found}")
              and not w.knows(ruler, f"deed_plot_begun_{found}")
              and (w.deed(f"deed_plot_begun_{found}") or {}).get("kind") == "plot_begun")
        st0 = int(p["strength"])
        # the cook (a job-fit, aggrieved, deceitful insider) is approached on a later step;
        # hold the unrelated weekly leak die off (Section B tests leaks) so a stray leader leak
        # on the first weekly step after genesis (whose day/pid depends on the world and on C4
        # Part 5's retuned P_START_*, 43db3bf8) cannot expose the plot before _recruit_step runs
        joined = ""
        keep_leak = (cp.LEAK_MIN, cp.LEAK_MAX)
        cp.LEAK_MIN, cp.LEAK_MAX = 0.0, 0.0
        try:
            for k in range(1, 5 * 7):
                w.cp.daily_pass(w.conn, started_day + k)
                if cook in {m["cid"] for m in w.members(found)}:
                    joined = cook
                    break
                if (w.plot(found) or {}).get("state") not in ("brewing", "ripe"):
                    break
        finally:
            cp.LEAK_MIN, cp.LEAK_MAX = keep_leak
        pnow = w.plot(found) or {}
        mem = {m["cid"]: m for m in w.members(found)}
        check("A.11 the weekly step recruits the job-fit insider (the aggrieved cook) as a 'recruit' with a "
              "conspired deed",
              joined == cook and mem.get(cook, {}).get("role") == "recruit"
              and (w.deed(f"deed_conspired_{found}_{cook}") or {}).get("kind") == "conspired",
              f"state={pnow.get('state')} members={list(mem)}")
        check("A.12 ... and the plot's strength went UP with the extra hand (and its secrecy DOWN)",
              int(pnow.get("strength") or 0) > st0 and int(pnow.get("secrecy") or 0) <= int(p["secrecy"]),
              f"{st0}->{pnow.get('strength')} secrecy {p['secrecy']}->{pnow.get('secrecy')}")

        # ---- the conscience and the Compassionate brake (pure motive, no dice) ---------
        h_plain = w.soul("hplain", court, traits=("Ambitious", "Schemer"))
        h_just = w.soul("hjust", court, traits=("Ambitious", "Schemer", "Honest", "Just"),
                        values=("Honest", "Just"))
        h_kind = w.soul("hkind", court, traits=("Ambitious", "Schemer", "Compassionate"))
        for h in (h_plain, h_just, h_kind):
            w.heir(h, top, 1)
            w.rival(h, ruler)
        s = w.snap(court, started_day + 40)
        sp = cp.motive_score(s, h_plain, ruler, court)[0]
        sj = cp.motive_score(s, h_just, ruler, court)[0]
        check("A.13 conscience bites: Honest + Just traits and the admired values Honest + Just take exactly "
              "14 + 12 + 8 + 8 off the same grievance", sp - sj == 42, f"{sp} vs {sj}")
        sk, wk = cp.motive_score(s, h_kind, ruler, court)
        pk = cp.pick_plot_kind_and_aim(s, h_kind, ruler, court, sk, wk)
        check("A.14 a Compassionate heir with no blood wrong never gets a KILL, however high his score "
              "(he undermines instead)", sk >= cp.KILL_SCORE_GATE and pk is not None and pk[0] == "undermine",
              f"{sk} {pk}")

        # ---- the realm's pressure is read from the ruler's TOP title ------------------------------
        from db import finance_engine as fe
        _pl, ex = cp.excluded_forts(w.conn)
        pick2 = None
        for crt, rl in sorted(wd["court_ruler"].items()):
            ri = wd["rulers"][rl]
            if crt in ex or ri["player"] or len(ri["tids"]) < 2 or ri["top_tid"] == sorted(ri["tids"])[0]:
                continue
            pick2 = (crt, rl, ri)
            break
        if not pick2:
            note("A.15 cannot run: no ruler in this world holds two titles with his top title not first by id")
            check("A.15 (staging) a multi-title ruler whose top title is not the first by id exists", False,
                  "none in this world")
        else:
            crt, rl, ri = pick2
            st = fe._load_state(w.conn)
            st["pressure"] = {t_: {"v": 0.0} for t_ in ri["tids"]}
            st["pressure"][ri["top_tid"]] = {"v": 60.0}
            fe._save_state(w.conn, st)
            hh = w.soul("hp", crt, traits=("Ambitious",))
            w.heir(hh, ri["top_tid"], 1)
            s2 = w.snap(crt, started_day + 40)
            sc2, why2 = cp.motive_score(s2, hh, rl, crt)
            check("A.15 a realm in turmoil (risings pressure 60 on the ruler's TOP title) gives his heir the "
                  "'rising_pressure' motive - the pressure is read from the title risings keeps it on (top tier)",
                  "rising_pressure" in why2,
                  f"{why2}: court_plots.motive_score reads pressure at titles_of[ruler][0] = "
                  f"{sorted(ri['tids'])[0]} (first by id), but risings/finance keep it on the top title "
                  f"{ri['top_tid']}")
    finally:
        w.close()


# ======================================================================================
# B. EVERY EXTRA MOUTH, AND THE SPYMASTER'S WATCH
# ======================================================================================
def _watch_sample(tag, spy_mode):
    """60 plots, each a leader + an Honest drunkard recruit, two weeks of the real step.
    spy_mode 'home': the ruler's spymaster (intrigue 20) is at home and outside the plot;
    'gaoled': he is in irons; 'member': he sits inside every plot. -> (exposed, total)"""
    w = World(tag)
    try:
        court, ruler, wd = w.pick_court()
        if not court:
            return None
        from db import officer_missions as om, dungeon
        top = wd["rulers"][ruler]["top_tid"]
        spy = om.seat_holder(w.conn, ruler, "spymaster")
        w.set_skill(spy, intrigue=20)
        w.set_skill(ruler, intrigue=0)
        w.only_courts(court)
        if spy_mode == "gaoled":
            dungeon.capture(w.conn, spy, top, w.d0, cause="probe")
        ids = []
        for i in range(60):
            ld = w.soul("wl", court, intrigue=8)
            w.rival(ld, ruler)
            rc = w.soul("wr", court, noble=False, roles=["Servant"], traits=("Honest", "Drunkard"), intrigue=5)
            mem = [(rc, "recruit", "cook")]
            if spy_mode == "member":
                mem.append((spy, "supporter", ""))
            ids.append(w.mkplot("kill", "poison", ld, ruler, court, members=mem, strength=30,
                                secrecy=70, state="brewing", started=(w.d0 - 3) * 1440 + 800,
                                ripe=(w.d0 + 900) * 1440))
        d = w.next_day(court, w.d0)
        w.run(d, d + 8)
        states = [(w.plot(p) or {}).get("state") for p in ids]
        return states.count("exposed"), len(ids), states
    finally:
        w.close()


def section_b():
    print("\nB. every extra mouth, and the spymaster's watch", flush=True)
    w = World("b")
    cp = w.cp
    try:
        court, ruler, wd = w.pick_court()
        if not court:
            check("B.0 a court", False)
            return
        from db import officer_missions as om, dungeon
        top = wd["rulers"][ruler]["top_tid"]
        d0 = w.d0
        w.only_courts(court)
        ld = w.soul("bl", court, intrigue=10)
        sup = w.soul("bs", court, intrigue=9)
        rec = w.soul("br", court, noble=False, roles=["Cook"], intrigue=6)
        w.rival(ld, ruler)
        s = w.snap(court, d0)
        L = {"cid": ld, "role": "leader"}
        S = {"cid": sup, "role": "supporter"}
        R = {"cid": rec, "role": "recruit"}
        st1, sec1 = cp._strength_secrecy(s, "poison", [L], 10)
        st2, sec2 = cp._strength_secrecy(s, "poison", [L, S], 10)
        st3, sec3 = cp._strength_secrecy(s, "poison", [L, S, R], 10)
        check("B.1 each extra mouth RAISES the plot's strength (a supporter, then a job-fit cook) ...",
              st1 < st2 < st3, f"{st1} {st2} {st3}")
        check("B.2 ... and LOWERS its secrecy", sec1 > sec2 > sec3, f"{sec1} {sec2} {sec3}")
        plot = {"target_id": ruler}

        def leak_any(members, watch):
            q = 1.0
            for m in members:
                q *= 1.0 - cp._leak_p(s, m, plot, watch)
            return 1.0 - q
        l1, l2, l3 = leak_any([L], 10), leak_any([L, S], 10), leak_any([L, S, R], 10)
        check("B.3 ... and the court's odds that SOMEONE leaks each week rise with every mouth",
              l1 < l2 < l3, f"{l1:.4f} {l2:.4f} {l3:.4f}")

        # the watch itself
        day = d0 + 3
        home_w, spy, outside = cp._watch_for(w.conn, s, ruler, ld, ruler, {ld}, day)
        in_plot_w, _spy2, outside2 = cp._watch_for(w.conn, s, ruler, ld, ruler, {ld, spy}, day)
        w.set_skill(spy, intrigue=20)
        w.set_skill(ruler, intrigue=0)
        s = w.snap(court, d0)
        home_w, spy, outside = cp._watch_for(w.conn, s, ruler, ld, ruler, {ld}, day)
        in_plot_w, _s2, outside2 = cp._watch_for(w.conn, s, ruler, ld, ruler, {ld, spy}, day)
        dungeon.capture(w.conn, spy, top, d0, cause="probe")
        s2 = w.snap(court, d0)
        gaol_w, _s3, outside3 = cp._watch_for(w.conn, s2, ruler, ld, ruler, {ld}, day)
        check("B.4 a spymaster at home and outside the plot raises the bar (intrigue 20 -> watch >= 23, "
              "outside=True)", home_w >= 23 and outside is True, f"{home_w} {outside}")
        check("B.5 the SAME spymaster sitting inside the plot is no watch at all (outside=False, the "
              "target's own wits only)", in_plot_w < home_w and outside2 is False, f"{in_plot_w} {outside2}")
        check("B.6 a spymaster in irons is no watch either", gaol_w < home_w and outside3 is False,
              f"{gaol_w} {outside3}")
    finally:
        w.close()
    res_home = _watch_sample("bh", "home")
    res_gaol = _watch_sample("bg", "gaoled")
    res_mem = _watch_sample("bm", "member")
    if not (res_home and res_gaol and res_mem):
        check("B.7 the exposure trials ran", False)
        return
    note(f"B: plots exposed in two weeks of 60: spymaster home={res_home[0]}, in irons={res_gaol[0]}, "
         f"in the plot={res_mem[0]}")
    check("B.7 over 60 seeded plots, a high-intrigue spymaster at home exposes MORE of them than the same "
          "court with him in irons", res_home[0] > res_gaol[0] and res_home[0] > 0,
          f"{res_home[0]} vs {res_gaol[0]}")
    check("B.8 ... and than the same court with him sitting INSIDE the plots (his own conspiracy is his blind "
          "spot)", res_home[0] > res_mem[0], f"{res_home[0]} vs {res_mem[0]}")


# ======================================================================================
# D. THE REAL OUTCOMES, every (kind, aim)
# ======================================================================================
def _pick_day(w, pid, pred, span=500):
    for k in range(span):
        if pred(w.d0 + 1 + k):
            return w.d0 + 1 + k
    return 0


def section_d():
    print("\nD. the real outcomes, every (kind, aim)", flush=True)
    from db import (conditions, council_engine, fight, officer_missions as om, plot_strike, purse,
                    finance_engine as fe, lieges)
    from db.off_screen_engine import h01 as H
    w = World("d")
    cp, out, plots = w.cp, w.out, w.plots
    try:
        court, ruler, wd = w.pick_court()
        check("D.0 an off-screen court to stage in", bool(court), court)
        if not court:
            return
        top = wd["rulers"][ruler]["top_tid"]
        liege = wd["liege_of"].get(ruler, "")
        w.only_courts()                    # no court steps: the poison care and the outcomes only
        ctx = w.ctx(court, ruler, 0, wd)

        # ================== D1. kill / poison ==================================
        ldr = w.soul("pl", court, intrigue=12)
        tgt = w.soul("pt", court)
        cook = w.soul("pc", court, noble=False, roles=["Cook"], intrigue=6)
        pid = w.mkplot("kill", "poison", ldr, tgt, court, members=[(cook, "recruit", "cook")],
                       strength=95, secrecy=70, state="ripe")
        p_deliver = out._edge(95, 0, 0.45, 95.0, 0.15, 0.88)
        p_caught = out._edge(0, 70, 0.22, 110.0, 0.05, 0.55)
        day = _pick_day(w, pid, lambda d: H(f"cplot_strike|{pid}|{d}") < p_deliver
                        and H(f"cplot_caught|{pid}|{d}") >= p_caught)
        res = out.resolve_strike(w.conn, w.plot(pid), w.members(pid), ctx, day)
        cond = w.poison_of(tgt)
        check("D1.1 kill/poison: the cup reaches him - a poison condition with a doom day 4..6 days out, plot "
              "'succeeded' (not abandoned), the deed a secret to everyone but the ring",
              res.get("ok") and res.get("outcome") == "poisoned" and cond is not None
              and day + 4 <= int(cond.get("doom_day") or 0) <= day + 6
              and w.plot(pid)["state"] == "succeeded" and w.knows(ldr, f"deed_poison_{pid}")
              and not w.knows(ruler, f"deed_poison_{pid}") and not w.knows(tgt, f"deed_poison_{pid}")
              and res.get("exposed") is False, f"{res} {cond}")
        check("D1.2 the HAND that serves the cup is the job-fit cook in the ring (C4's recruit step stores "
              "job = the household role key, 'cook')",
              res.get("poisoner_cid") == cook,
              f"poisoner was {res.get('poisoner_cid')} (leader {ldr}, cook {cook}): _strike_poison picks the "
              f"hand by job in ('food','cup','physic') but court_plots._recruit_step writes job=role_key")
        # a plot whose target is dead is abandoned, nothing struck
        ghost = w.soul("pg", court)
        pid_g = w.mkplot("kill", "poison", w.soul("pgl", court), ghost, court, strength=95)
        w.conn.execute("MATCH (c:Character {id: $c}) SET c.is_dead = true", {"c": ghost})
        r_g = out.resolve_strike(w.conn, w.plot(pid_g), w.members(pid_g), ctx, day)
        check("D1.3 a plot whose target is already dead is dropped, nothing done",
              r_g.get("state") == "abandoned" and w.plot(pid_g)["state"] == "abandoned", str(r_g))

        # ---- the court physician's chance, and a physician IN the plot ------------
        def poisoned_patient(tag, doom_after, physician, in_plot):
            """A fresh patient poisoned the way the strike poisons, a fresh leader, and
            (in_plot) the physician sworn into the plot against him."""
            pat = w.soul(tag, court)
            at = (w.d0 + 1) * 1440 + 21 * 60
            conditions.add(w.conn, pat, "poison", 4, at, source="sickness", detail="a sudden, violent sickness",
                           by=ldr, hp_cost=50, doom_day=w.d0 + 1 + doom_after)
            if in_plot:
                lx = w.soul(tag + "L", court)
                px = w.mkplot("kill", "poison", lx, pat, court, members=[(physician, "recruit", "physician")],
                              strength=60, state="brewing")
            return pat

        def would_cure(pat, phys, day_ord, learning):
            c = w.poison_of(pat) or {}
            days_left = int(c.get("doom_day") or 0) - day_ord
            key = f"poison_cure:{pat}:{phys}:{int(c.get('at') or 0)}:{day_ord}"
            return conditions._roll_01(key) < conditions.poison_cure_prob(learning, days_left)

        treats = []
        real_treat = conditions.treat

        def spy_treat(conn, phys, pat, now_min, *a, **kw):
            treats.append((phys, pat))
            return real_treat(conn, phys, pat, now_min, *a, **kw)
        conditions.treat = spy_treat
        try:
            w.cp.seed_state(w.conn, w.d0 + 1)
            cured_pat = cured_doc = None
            for _try in range(30):
                doc = w.soul("doc", court, noble=False, roles=["Physician"], learning=18)
                pat = poisoned_patient("sick", 5, doc, False)
                if would_cure(pat, doc, w.d0 + 2, 18):
                    cured_pat, cured_doc = pat, doc
                    break
            check("D1.4 (staging) a poisoned lord whose court physician would, on the keyed die, break the "
                  "poison on the first morning", cured_pat is not None, "30 tries")
            if cured_pat:
                before = w.poison_of(cured_pat)
                r = w.cp.daily_pass(w.conn, w.d0 + 2)
                after = w.poison_of(cured_pat)
                from db import household_generator as hg
                healers = [ph_ for (ph_, pt_) in treats if pt_ == cured_pat]
                is_doc = bool(healers) and all(
                    hg.role_key_of(list((_one(w.conn, "MATCH (c:Character {id: $c}) RETURN c.roles", {"c": h_}) or [[]])[0]))
                    == "physician" for h_ in healers)
                check("D1.5 the court's physician physics him off-screen by conditions.treat and the poison "
                      "breaks (doom day lifted)", r.get("treated", 0) >= 1 and is_doc and before
                      and int(before["doom_day"]) > 0
                      and (after is None or int(after.get("doom_day") or 0) == 0 or after.get("doom_lifted")),
                      f"{r} healers={healers} before={before} after={after}")

            # every OTHER healer leaves the court (other physicians away, the chaplain unseated), so a
            # physician sworn into the plot is the only hand that could save the man
            from db import household_generator as hg
            for cid_, roles_ in _rows(w.conn, "MATCH (c:Character) WHERE c.home_id = $h RETURN c.id, c.roles "
                                              "ORDER BY c.id", {"h": court}):
                if hg.role_key_of(list(roles_ or [])) == "physician":
                    w.conn.execute("MATCH (c:Character {id: $c}) SET c.home_id = 'probe_away'", {"c": cid_})
            chap = om.seat_holder(w.conn, ruler, "chaplain")
            if chap:
                w.conn.execute("MATCH (c:Character {id: $c}) SET c.council_of = ''", {"c": chap})
            sworn_pat = sworn_doc = None
            for _try in range(30):
                doc = w.soul("sdoc", court, noble=False, roles=["Physician"], learning=18)
                pat = poisoned_patient("ssick", 12, doc, True)
                if would_cure(pat, doc, w.d0 + 3, 18):
                    sworn_pat, sworn_doc = pat, doc
                    break
            check("D1.6 (staging) a patient whose only physician WOULD cure him on the keyed die, but who "
                  "sits in the plot against him", sworn_pat is not None, "30 tries")
            if sworn_pat:
                doom0 = int(w.poison_of(sworn_pat)["doom_day"])
                n0 = len(treats)
                for d in range(w.d0 + 3, w.d0 + 6):
                    w.cp.daily_pass(w.conn, d)
                c = w.poison_of(sworn_pat)
                asked = [t for t in treats[n0:] if t[1] == sworn_pat]
                check("D1.7 a physician IN the plot withholds the antidote: never asked to treat him, the doom "
                      "day stands", not asked and c is not None and int(c.get("doom_day") or 0) == doom0
                      and not c.get("doom_lifted"), f"asked={asked} {c}")
                # the control: the SAME man, the same physician, once he is out of the plot, is physicked
                sworn_plots = [p_ for p_ in plots.plots_targeting(w.conn, sworn_pat, kind="kill", aim="poison",
                                                                  active_only=False)]
                for p_ in sworn_plots:
                    plots.remove_member(w.conn, p_["id"], sworn_doc)
                w.cp.daily_pass(w.conn, w.d0 + 6)
                asked2 = [t for t in treats[n0:] if t[1] == sworn_pat]
                check("D1.8 (control) take the physician out of the plot and he is at the bedside the next "
                      "morning - so the withholding was the plot, nothing else", bool(asked2)
                      and asked2[-1][0] == sworn_doc, f"asked={asked2}")
        finally:
            conditions.treat = real_treat

        # ================== D2. kill / blade ===================================
        spy_state = {}
        real_quick = fight.quick

        def spy_quick(conn, a, b, **kw):
            for pid_, st in spy_state.get("watch", {}).items():
                spy_state.setdefault("seen", {})[pid_] = (plots.get_plot(conn, pid_) or {}).get("state")
            return real_quick(conn, a, b, **kw)
        fight.quick = spy_quick
        try:
            got = {"dead": None, "failed": None}
            for tryn in range(10):
                if got["dead"] and got["failed"]:
                    break
                strong_side = got["dead"] is None
                if strong_side:
                    la = w.soul("bs", court, martial=20, health=100, traits=("Brave",))
                    ra = w.soul("bg", court, martial=18, roles=["Guard"], noble=False, health=100)
                    tb = w.soul("bt", court, martial=0, health=8)
                else:
                    la = w.soul("bw", court, martial=0, health=30)
                    ra = None
                    tb = w.soul("bh", court, martial=20, health=100, traits=("Brave",))
                mem = [(ra, "recruit", "guard")] if ra else []
                pid_b = w.mkplot("kill", "blade", la, tb, court, members=mem, strength=95, state="ripe")
                spy_state["watch"] = {pid_b: 1}
                dayb = _pick_day(w, pid_b, lambda d: True)
                rb = out.resolve_strike(w.conn, w.plot(pid_b), w.members(pid_b), ctx, dayb)
                if not rb.get("ok"):
                    note(f"D2 try {tryn}: {rb}")
                    continue
                rec = (pid_b, la, ra, tb, rb)
                if rb.get("dead") and got["dead"] is None:
                    got["dead"] = rec
                if not rb.get("dead") and got["failed"] is None and not strong_side:
                    got["failed"] = rec
        finally:
            fight.quick = real_quick
        check("D2.1 kill/blade staged both ways (a hard hand against a weak man, a weak hand against a hard "
              "man)", got["dead"] is not None and got["failed"] is not None,
              f"dead={bool(got['dead'])} failed={bool(got['failed'])}")
        if got["dead"]:
            pid_b, la, ra, tb, rb = got["dead"]
            check("D2.2 the plot is 'struck' BEFORE the fight (so the target's death cannot erase the outcome) ...",
                  spy_state["seen"].get(pid_b) == "struck", str(spy_state.get("seen")))
            check("D2.3 ... the target dies through death_engine and the plot ends 'succeeded', not 'abandoned'",
                  w.dead(tb) and w.plot(pid_b)["state"] == "succeeded" and rb.get("outcome") == "blade_killed",
                  f"{w.dead(tb)} {w.plot(pid_b)['state']} {rb}")
        if got["failed"]:
            pid_b, la, ra, tb, rb = got["failed"]
            check("D2.4 a blade that fails to kill ends the plot 'failed', the target lives and saw steel: the "
                  "plot is OUT (exposed)", not w.dead(tb) and w.plot(pid_b)["state"] == "failed"
                  and rb.get("outcome") == "blade_failed" and rb.get("exposed") is True, str(rb))

        # ================== D3. undermine / council ==============================
        seat, holder = seat_target(w, ruler)
        check("D3.0 (staging) the ruler has a sitting councillor to unseat", bool(holder), f"{seat} {holder}")
        if holder:
            lc = w.soul("cl", court, intrigue=14, diplomacy=14, learning=14, traits=("Ambitious",))
            pid_c = w.mkplot("undermine", "council", lc, holder, court, strength=95, state="ripe")
            p_ok = out._edge(95, 0, 0.45, 90.0, 0.20, 0.85)
            dayc = _pick_day(w, pid_c, lambda d: H(f"cplot_council|{pid_c}|{d}") < p_ok)
            rc = out.resolve_strike(w.conn, w.plot(pid_c), w.members(pid_c), ctx, dayc)
            still = om.seat_holder(w.conn, ruler, seat)
            dis = w.conn.execute("MATCH (d:Deed) WHERE d.kind = 'officer_dismissed' RETURN d.id ORDER BY d.id")
            ids = []
            while dis.has_next():
                ids.append(dis.get_next()[0])
            check("D3.1 undermine/council: the councillor is put out of his seat through council_engine "
                  "(seat no longer his, an officer_dismissed deed), plot 'succeeded'",
                  rc.get("ok") and rc.get("outcome") == "council_dismissed" and still != holder
                  and w.plot(pid_c)["state"] == "succeeded" and bool(ids), f"{rc} seat->{still} {len(ids)}")
            check("D3.2 the leader takes the seat exactly when the ruler could seat him (the appoint path); "
                  "never half done", bool(rc.get("seated_leader")) == (still == lc), f"{rc} seat->{still}")
            note(f"D3: seated_leader={rc.get('seated_leader')} (an eligible-or-not outcome, both are fine)")

        # ================== D4. undermine / dues =================================
        if liege:
            ltop = lieges.top_title(w.conn, liege)
            st = fe._load_state(w.conn)
            st.setdefault("pressure", {})[ltop] = {"v": 20.0}
            fe._save_state(w.conn, st)
            _set_opinion(w.conn, liege, ruler, 10)
            pid_d = w.mkplot("undermine", "dues", ruler, liege, court, strength=95, state="ripe")
            p_ok = out._edge(95, 0, 0.50, 95.0, 0.25, 0.88)
            dayd = _pick_day(w, pid_d, lambda d: H(f"cplot_dues|{pid_d}|{d}") < p_ok)
            mult0 = plot_strike.withheld_dues_mult(w.conn, ruler, liege, dayd)
            rd = out.resolve_strike(w.conn, w.plot(pid_d), w.members(pid_d), ctx, dayd)
            fs = fe._load_state(w.conn)
            store = (fs.get("plot_withheld_dues") or {}).get(ltop) or {}
            mult1 = plot_strike.withheld_dues_mult(w.conn, ruler, liege, dayd + 1)
            op = _one(w.conn, "MATCH (a:Character {id: $a})-[r:OPINION_OF]->(b:Character {id: $b}) RETURN r.score",
                      {"a": liege, "b": ruler})
            vt_ids = {f"title:{r[0]}" for r in _rows(w.conn, "MATCH (c:Character {id: $c})-[:HOLDS_TITLE]->(t:TitleNode) "
                                                               "RETURN t.id", {"c": ruler})}
            zero = {k for b in (fs.get("plot_withheld_dues") or {}).values() for k, v in b.items()
                    if float(v.get("mult", 1)) == 0.0}
            check("D4.1 undermine/dues: C2's withheld-dues store (fin_state plot_withheld_dues) now carries the "
                  "vassal's title at mult 0.0 for the days of the withholding",
                  rd.get("ok") and rd.get("outcome") == "withhold_dues" and bool(zero & vt_ids),
                  f"{rd} store={fs.get('plot_withheld_dues')}")
            check("D4.2 ... so withheld_dues_mult(vassal, lord) falls below 1 (from 1.0)",
                  mult0 == 1.0 and mult1 < 1.0, f"{mult0} -> {mult1}")
            check("D4.3 ... the lord's regard of the defiant vassal drops by 15 and the lord's realm pressure "
                  "rises", op is not None and int(op[0]) == -5
                  and float(((fs.get("pressure") or {}).get(ltop) or {}).get("v", 0)) == 24.0,
                  f"opinion={op} pressure={((fs.get('pressure') or {}).get(ltop))}")

        # ================== D5. undermine / slander ==============================
        from db import deeds
        ls = w.soul("sl", court, traits=("Deceitful",), intrigue=14)
        ts = w.soul("st", court)
        talk = [w.soul("tk", court) for _ in range(4)]
        d_theft = deeds.record(w.conn, "theft", ts, victim_id=ruler, place_id=court, fort_id=court,
                               minute=(w.d0 - 5) * 1440 + 700, teach_doers=False)
        deeds.learn(w.conn, ls, d_theft, "told", (w.d0 - 4) * 1440, feel=False, queue=False)
        pid_s = w.mkplot("undermine", "slander", ls, ts, court, strength=95, state="ripe")
        p_ok = out._edge(95, 0, 0.52, 95.0, 0.25, 0.90)
        days = _pick_day(w, pid_s, lambda d: H(f"cplot_slander|{pid_s}|{d}") < p_ok)
        rs = out.resolve_strike(w.conn, w.plot(pid_s), w.members(pid_s), ctx, days)
        told = [t for t in rs.get("talkers") or [] if w.knows(t, d_theft)]
        check("D5.1 undermine/slander with a true shameful deed the leader KNOWS: that deed is told to the "
              "court's talkers (never one invented)", rs.get("outcome") == "slander_true"
              and rs.get("deed_id") == d_theft and told and len(told) == len(rs["talkers"]), str(rs))
        far = _one(w.conn, "MATCH (c:Character) WHERE NOT coalesce(c.is_dead, false) AND c.home_id <> $h "
                           "AND c.home_id <> '' RETURN c.id ORDER BY c.id LIMIT 1", {"h": court})
        check("D5.2 ... Speed of Word: it reaches that court's talkers only - not the player, not a soul of "
              "another house", not w.knows(w.player, d_theft) and not (far and w.knows(far[0], d_theft)),
              f"player={w.knows(w.player, d_theft)} far={far}")
        ls2 = w.soul("sl2", court, traits=("Deceitful",), intrigue=14)
        ts2 = w.soul("st2", court)
        pid_s2 = w.mkplot("undermine", "slander", ls2, ts2, court, strength=95, state="ripe")
        p_ok = out._edge(95, 0, 0.52, 95.0, 0.25, 0.90)
        days2 = _pick_day(w, pid_s2, lambda d: H(f"cplot_slander|{pid_s2}|{d}") < p_ok)
        rs2 = out.resolve_strike(w.conn, w.plot(pid_s2), w.members(pid_s2), ctx, days2)
        check("D5.3 undermine/slander with NO known deed: a deceitful plotter plants a rumour (a rumour deed "
              "and the slander deed), told to the court's talkers",
              rs2.get("outcome") == "slander_planted" and bool(rs2.get("rumour_id"))
              and bool(rs2.get("deed_id")) and rs2.get("talkers")
              and all(w.knows(t, rs2["rumour_id"]) for t in rs2["talkers"]), str(rs2))

        # ================== D6. undermine / skim =================================
        ldk = w.soul("kl", court, roles=["Steward"], traits=("Greedy",))
        chest0 = w.chest(top)
        if chest0 < 400:
            w.conn.execute("MATCH (t:TitleNode {id: $t}) SET t.gold = 4000", {"t": top})
            chest0 = w.chest(top)
        pid_k = w.mkplot("undermine", "skim", ldk, ruler, court, strength=95, state="ripe")
        p_ok = out._edge(95, 0, 0.48, 95.0, 0.20, 0.85)
        dayk = _pick_day(w, pid_k, lambda d: H(f"cplot_skim|{pid_k}|{d}") < p_ok
                         and H(f"cplot_skim_audit|{pid_k}|{d}") >= 0.20)
        tot0, lg0 = w.gold_total(), int(purse.balance(w.conn, ("char", ldk)))
        rk = out.resolve_strike(w.conn, w.plot(pid_k), w.members(pid_k), ctx, dayk)
        tot1, lg1, chest1 = w.gold_total(), int(purse.balance(w.conn, ("char", ldk))), w.chest(top)
        check("D6.1 undermine/skim: the steward's purse takes exactly what left the title chest ...",
              rk.get("outcome") == "skimmed" and rk.get("skimmed", 0) > 0
              and lg1 - lg0 == rk["skimmed"] and chest0 - chest1 == rk["skimmed"], f"{rk} {lg0}->{lg1} {chest0}->{chest1}")
        check("D6.2 ... and no coin was made or lost: the sum of every purse and chest is unchanged to the penny",
              tot0 == tot1, f"{tot0} -> {tot1}")
        check("D6.3 ... an embezzlement deed is recorded, the plot 'succeeded'",
              (w.deed(f"deed_skim_{pid_k}") or {}).get("kind") == "embezzlement"
              and w.plot(pid_k)["state"] == "succeeded")
        _check_law10(w)
    finally:
        fight.quick = real_quick if "real_quick" in dir() else fight.quick
        w.close()


# ======================================================================================
# G. KUZU LAW 10 - no NULL string column in what C4 writes
# ======================================================================================
def _check_law10(w):
    bad = {}
    for tbl in ("PlotNode", "Deed", "LedgerNode", "CaseNode"):
        try:
            cols = [(r[1], r[2]) for r in _rows(w.conn, f"CALL table_info('{tbl}') RETURN *")]
        except Exception as exc:
            note(f"G: {tbl} not in this world ({str(exc)[:60]})")
            continue
        for name, typ in cols:
            if str(typ).upper() != "STRING":
                continue
            n = _one(w.conn, f"MATCH (x:{tbl}) WHERE x.{name} IS NULL RETURN count(*)")[0]
            if n:
                bad[f"{tbl}.{name}"] = n
    check("G.1 Kuzu Law 10: no NULL string column on PlotNode, Deed, LedgerNode or CaseNode after every "
          "strike and plot this probe wrote", not bad, str(bad))


# ======================================================================================
# E. EXPOSURE - the ruler learns, the counterplay acts; a vassal's plot is answered by the LIEGE
# ======================================================================================
def section_e():
    print("\nE. exposure", flush=True)
    from db import plots, deeds
    from db.off_screen_engine import h01 as H
    w = World("e")
    out = w.out
    try:
        court, ruler, wd = w.pick_court()
        check("E.0 an off-screen court to stage in", bool(court), court)
        if not court:
            return
        liege = wd["liege_of"].get(ruler, "")
        w.only_courts()
        ctx = w.ctx(court, ruler, 0, wd)
        day = w.d0 + 5

        # ---- E1. the ruler's own court: a ripe poison plot is found out -------------------
        ldr = w.soul("xl", court)
        tgt = w.soul("xt", court)
        cook = w.soul("xc", court, noble=False, roles=["Cook"])
        sup = w.soul("xs", court)
        inf = w.soul("xi", court)
        pid = w.mkplot("kill", "poison", ldr, tgt, court,
                       members=[(cook, "recruit", "cook"), (sup, "supporter", "")], state="ripe")
        begun, cons = f"deed_plot_begun_{pid}", f"deed_conspired_{pid}_{cook}"
        check("E1.0 (staging) the ring's secrets are unknown to the ruler beforehand",
              not w.knows(ruler, begun) and not w.knows(ruler, cons))
        res = out.resolve_exposure(w.conn, w.plot(pid), w.members(pid), ctx, day, informer_cid=inf,
                                   after_strike=False)
        p = w.plot(pid)
        check("E1.1 the plot ends 'exposed' with the day marked", p["state"] == "exposed"
              and (p.get("detail_obj") or {}).get("exposed_day") == day, str(p))
        check("E1.2 the RULER learns the leader's beginning and the recruit's pact (not the player)",
              w.knows(ruler, begun) and w.knows(ruler, cons) and not w.knows(w.player, begun)
              and not w.knows(w.player, cons), str(res))
        acted = res.get("acted") or []
        check("E1.3 dungeon.npc_ruler_counterplay ACTS on what he learned (a ripe poison plot with the plotter "
              "in his hall)", bool(acted), str(res))
        arrests = [a for a in acted if a.get("action") == "arrest"]
        held_by = _one(w.conn, "MATCH (c:Character)-[:PRISONER_OF]->(t:TitleNode) WHERE c.id = $c RETURN t.id",
                       {"c": ldr})
        check("E1.4 a RIPE poison plot on the lord's own life, with the noble leader standing in his hall: the "
              "lord seizes him (npc_ruler_counterplay's 'urgent' rule: a ripe plot, or one that means murder)",
              bool(arrests) and ldr in {a["cid"] for a in arrests} and w.prisoner(ldr)
              and held_by is not None and held_by[0] in wd["rulers"][ruler]["tids"],
              f"acted={acted}. resolve_exposure marks the plot 'exposed' BEFORE the counterplay reads it "
              f"(plots._expose_plot), so `plot.state == 'ripe'` is never true; and C4's aim is 'poison'/'blade' "
              f"(kind 'kill'), not the 'poison_plot' the urgency test names - an honourable ruler only confronts")
        # the commoner in the ring: arrested, charged or confronted - something was DONE to him
        cook_did = [a for a in acted if a["cid"] == cook]
        cases = _rows(w.conn, "MATCH (k:CaseNode) WHERE k.deed_id IN $d RETURN k.id, coalesce(k.accused_id, ''), "
                              "k.crime ORDER BY k.id", {"d": [begun, cons]})
        note(f"E1: the commoner recruit -> {cook_did}; cases on the plot's deeds -> {cases}")
        check("E1.6 the commoner recruit is dealt with too (arrest, a charge at court, or a confrontation)",
              bool(cook_did) or any(c[1] == cook for c in cases), f"{acted} {cases}")

        # ---- E1c. control: a RUTHLESS lord does seize the noble plotter in his hall -------------------
        from db import temperament
        w.conn.execute("MATCH (c:Character {id: $c}) SET c.visible_traits = ['Vengeful', 'Arbitrary', 'Sadistic'], "
                       "c.hidden_traits = [], c.values = []", {"c": ruler})
        vals = temperament.values_of(w.conn, ruler)
        check("E1c.0 (staging) the ruler is now ruthless by his own values (vengefulness - honour >= 15)",
              vals.get("vengefulness", 0) - vals.get("honour", 0) >= 15, str(vals))
        ldr_r = w.soul("rl", court)
        tgt_r = w.soul("rt", court)
        pid_r = w.mkplot("kill", "poison", ldr_r, tgt_r, court, state="ripe")
        rr = out.resolve_exposure(w.conn, w.plot(pid_r), w.members(pid_r), ctx, day + 2, informer_cid=inf,
                                  after_strike=False)
        held_r = _one(w.conn, "MATCH (c:Character)-[:PRISONER_OF]->(t:TitleNode) WHERE c.id = $c RETURN t.id",
                      {"c": ldr_r})
        check("E1c.1 the ruthless lord's counterplay ARRESTS the noble leader: a real PRISONER_OF edge to the "
              "ruler's own title, the cause treason", w.prisoner(ldr_r) and held_r is not None
              and held_r[0] in wd["rulers"][ruler]["tids"]
              and any(a.get("action") == "arrest" and a.get("cause") == "treason" for a in rr.get("acted") or []),
              str(rr))

        # ---- E2. a strike that succeeded and was then caught keeps its 'succeeded' state -----------
        ldr2 = w.soul("yl", court, intrigue=12)
        tgt2 = w.soul("yt", court)
        cook2 = w.soul("yc", court, noble=False, roles=["Cook"])
        pid2 = w.mkplot("kill", "poison", ldr2, tgt2, court, members=[(cook2, "recruit", "cook")],
                        strength=95, secrecy=10, state="ripe")
        p_deliver = out._edge(95, 0, 0.45, 95.0, 0.15, 0.88)
        p_caught = out._edge(0, 10, 0.22, 110.0, 0.05, 0.55)
        d2 = 0
        for k in range(1, 900):
            dd = w.d0 + k
            if H(f"cplot_strike|{pid2}|{dd}") < p_deliver and H(f"cplot_caught|{pid2}|{dd}") < p_caught:
                d2 = dd
                break
        r2 = out.resolve_strike(w.conn, w.plot(pid2), w.members(pid2), ctx, d2)
        p2 = w.plot(pid2)
        check("E2.1 a poisoning that is caught on the day keeps 'succeeded' (the deed is done and now known) "
              "and the ruler learns the crime itself",
              r2.get("outcome") == "poisoned" and r2.get("exposed") is True and p2["state"] == "succeeded"
              and (p2.get("detail_obj") or {}).get("exposed_day") == d2
              and w.knows(ruler, f"deed_poison_{pid2}"), f"{r2} {p2['state']}")

        # ---- E3. a VASSAL'S plot against his NPC liege is answered by the LIEGE ----------------
        if not liege:
            check("E3.0 the court's ruler has a liege", False)
            return
        ctx_v = w.ctx(court, ruler, 0, wd)       # the court's ruler IS the plotter
        cook3 = w.soul("vc", court, noble=False, roles=["Cook"])
        pid3 = w.mkplot("kill", "poison", ruler, liege, court, members=[(cook3, "recruit", "cook")],
                        state="ripe")
        b3, c3 = f"deed_plot_begun_{pid3}", f"deed_conspired_{pid3}_{cook3}"
        w.conn.execute("MATCH (c:Character {id: $c}) SET c.home_id = $h", {"c": ruler, "h": court})
        r3 = out.resolve_exposure(w.conn, w.plot(pid3), w.members(pid3), ctx_v, day + 1,
                                  informer_cid=inf, after_strike=False)
        check("E3.1 the wronged LIEGE learns the vassal's plot against him (the court's ruler is the plotter, so "
              "the target is who is told)", w.knows(liege, b3) and w.knows(liege, c3), str(r3))
        acted3 = r3.get("acted") or []
        pressed = _rows(w.conn, "MATCH (k:CaseNode) WHERE k.deed_id IN $d RETURN coalesce(k.accused_id, ''), "
                                "coalesce(k.state, '') ORDER BY k.id", {"d": [b3, c3]})
        note(f"E3: the liege's counterplay -> {acted3}; cases -> {pressed}")
        check("E3.2 ... and it is the LIEGE's counterplay that acts: the vassal (or his cook) is pressed, "
              "confronted or seized by him - the plotter does not judge his own plot",
              bool(acted3) and {a["cid"] for a in acted3} & {ruler, cook3}, str(r3))
        check("E3.3 ... and nothing was done in the plotter's own name (he is not the one who 'pressed': any case "
              "on these deeds has the liege for accuser)",
              all(_one(w.conn, "MATCH (k:CaseNode) WHERE k.deed_id = $d AND k.accused_id = $a "
                               "RETURN coalesce(k.accuser_id, '')", {"d": d_, "a": a_}) in (None, [liege])
                  for (a_, d_) in ((ruler, b3), (cook3, c3), (ruler, c3))),
              str(pressed))
    finally:
        w.close()


# ======================================================================================
# F. THE PLAYER
# ======================================================================================
def _player_sig(w):
    c = w.conn
    r = _one(c, "MATCH (p:Character {id: $p}) RETURN coalesce(p.gold, 0), coalesce(p.health, 100), "
                "coalesce(p.temp_traits, ''), coalesce(p.stress, 0), coalesce(p.is_dead, false)", {"p": w.player})
    kd = _one(c, "MATCH (p:Character {id: $p})-[k:KNOWS_DEED]->(d:Deed) RETURN count(*)", {"p": w.player})[0]
    kp = _one(c, "MATCH (p:Character {id: $p})-[k:KNOWS_DEED]->(d:Deed) WHERE d.kind IN "
                 "['plot_begun', 'conspired', 'pledged'] RETURN count(*)", {"p": w.player})[0]
    op = _one(c, "MATCH (p:Character {id: $p})-[o:OPINION_OF]->(x:Character) RETURN count(*), "
                 "coalesce(sum(o.score), 0)", {"p": w.player})
    es = _one(c, "MATCH (p:Character {id: $p})-[o:ESTEEM_OF]->(x:Character) RETURN count(*), "
                 "coalesce(sum(o.score), 0)", {"p": w.player})
    return (tuple(r), kd, kp, tuple(op), tuple(es))


def section_f():
    print("\nF. the player", flush=True)
    from db import (drama_engine, plot_strike, word, lieges, finance_engine as fe, plots,
                    officer_missions as om)
    from db.off_screen_engine import h01 as H
    w = World("f")
    cp, out = w.cp, w.out
    real_send = plot_strike._send_word_safe
    sent = []
    real_sw = word.send_word
    sw_log = []
    try:
        court, ruler, wd = w.pick_court()
        if not court:
            check("F.0 a court", False)
            return
        pl_top = wd["rulers"][w.player]["top_tid"]
        w.only_courts(court)

        def spy_safe(conn, *a, **kw):
            sent.append((a, kw))
            return real_safe(conn, *a, **kw)
        real_safe = real_send

        def spy_sw(conn, **kw):
            r = real_sw(conn, **kw)
            sw_log.append((kw.get("kind"), tuple(kw.get("subjects") or ()), r))
            return r
        plot_strike._send_word_safe = spy_safe
        word.send_word = spy_sw

        # ---- F1. nothing lethal is ever done to the player by a strike -------------------
        before = _player_sig(w)
        k1 = w.soul("fk", court)
        k2 = w.soul("fb", court, martial=20)
        for aim in ("poison", "blade"):
            pk = w.mkplot("kill", aim, w.soul("fx" + aim, court), w.player, court, strength=95, state="ripe")
            rk = out.resolve_strike(w.conn, w.plot(pk), w.members(pk), w.ctx(court, ruler, 0, wd), w.d0 + 9)
            check(f"F1.{aim} a kill/{aim} plot with the PLAYER as target is dropped at the strike "
                  "(abandoned, 'player_barred'), nothing done to him",
                  rk.get("reason") == "player_barred" and w.plot(pk)["state"] == "abandoned"
                  and w.poison_of(w.player) is None, str(rk))
        check("F1.sig the player's purse, health, conditions, stress, deeds known and regard edges are untouched",
              _player_sig(w) == before, f"{before} -> {_player_sig(w)}")

        # ---- F2. a DISTANT VASSAL in his own castle, by rule: dues / slander only -----------
        v = ruler
        vt = wd["rulers"][v]["top_tid"]
        w.conn.execute("MATCH (a:TitleNode {id: $a})-[r:DE_FACTO_VASSAL_OF]->(b:TitleNode) DELETE r", {"a": vt})
        w.conn.execute("MATCH (a:TitleNode {id: $a}), (b:TitleNode {id: $b}) CREATE (a)-[:DE_FACTO_VASSAL_OF]->(b)",
                       {"a": vt, "b": pl_top})
        w.conn.execute("MATCH (c:Character {id: $c}) SET c.visible_traits = ['Schemer', 'Deceitful'], "
                       "c.hidden_traits = [], c.values = []", {"c": v})
        _set_opinion(w.conn, v, w.player, -80)
        st = fe._load_state(w.conn)
        for t_ in wd["rulers"][v]["tids"]:
            st.setdefault("pressure", {})[t_] = {"v": 60.0}
        fe._save_state(w.conn, st)
        w2 = cp._world_rulers(w.conn)
        check("F2.0 (staging) the court's ruler is now a landed vassal of the player's title, in his own castle",
              w2["liege_of"].get(v) == w.player, str(w2["liege_of"].get(v)))
        s = w.snap(court, w.d0 + 1)
        sc, why = cp.motive_score(s, v, w.player, court)
        pick = cp.pick_plot_kind_and_aim(s, v, w.player, court, sc, why)
        check("F2.1 his motive against the player clears the bar, and the only thing the rule may pick for a "
              "target out of reach is dues or slander (never anything lethal)",
              sc >= cp.MOTIVE_THRESHOLD and pick in (("undermine", "dues"), ("undermine", "slander")),
              f"{sc} {why} {pick}")
        sig0 = _player_sig(w)
        day0 = w.next_day(court, w.d0 + 14)
        found = ""
        w.cp.seed_state(w.conn, day0 - 1)
        for k in range(0, 40 * 7):
            w.cp.daily_pass(w.conn, day0 + k)
            led = w.plots.plots_of(w.conn, v, roles=("leader",), active_only=False)
            led = [p for p in led if p["target_id"] == w.player]
            if led:
                found, fday = led[0]["id"], day0 + k
                break
        check("F2.2 by rule the vassal begins a plot against the player (natural dice)", bool(found),
              "none in 40 weeks")
        if found:
            p = w.plot(found)
            check("F2.3 ... and it is undermine/dues or undermine/slander, never a kill",
                  p["kind"] == "undermine" and p["aim"] in ("dues", "slander"), str(p))
            # let the weekly step run on (it may strike, be exposed, or sit) - every outcome is checked below
            for k in range(1, 12 * 7):
                w.cp.daily_pass(w.conn, fday + k)
            p = w.plot(found)
            note(f"F2: the vassal's plot ends the window in state '{p['state']}' ({p['aim']})")
        # the strike itself, forced on a dice-passing day, in the one aim the rule picked
        lead2 = w.soul("fz", court)
        pk = w.mkplot("undermine", "dues", v, w.player, court, strength=95, state="ripe",
                      started=(w.d0 - 50) * 1440 + 811)
        p_ok = out._edge(95, 0, 0.50, 95.0, 0.25, 0.88)
        dd = next(d for d in range(w.d0 + 20, w.d0 + 900) if H(f"cplot_dues|{pk}|{d}") < p_ok)
        sent.clear()
        rd = out.resolve_strike(w.conn, w.plot(pk), w.members(pk), w.ctx(court, ruler, 0, wd), dd)
        mult = plot_strike.withheld_dues_mult(w.conn, v, w.player, dd + 1)
        check("F2.4 the dues strike on the PLAYER'S realm goes into C2's withheld-dues store "
              "(withheld_dues_mult < 1) ...", rd.get("outcome") == "withhold_dues" and mult < 1.0,
              f"{rd} {mult}")
        check("F2.5 ... and he hears of it only by WORD (a bearer / a letter through _send_word_safe), no banner",
              len(sent) == 1, str(sent))
        sig1 = _player_sig(w)
        check("F2.6 nothing was written onto him: purse, health, conditions, stress, the plot deeds he knows, "
              "the regard edges - all as they were", sig1 == sig0, f"{sig0} -> {sig1}")
        allk = _rows(w.conn, "MATCH (p:PlotNode) WHERE p.target_id = $t AND p.kind = 'kill' "
                             "AND p.state IN ['brewing', 'ripe', 'struck', 'succeeded'] RETURN p.id",
                     {"t": w.player})
        check("F2.7 not one live or struck kill plot against the player stands anywhere in the world",
              not allk, str(allk))

        # ---- F3. the places the player stands are not stepped -------------------------------------
        for t_ in wd["rulers"][v]["tids"]:        # ease the heat so F3 is about the exclusion alone
            pass
        w3 = World("f3")
        try:
            c3, r3, wd3 = w3.pick_court()
            _pl, ex = w3.cp.excluded_forts(w3.conn)
            seat = sorted(ex)[0] if ex else ""
            check("F3.0 (staging) the player's seat is an excluded fort", bool(seat), str(ex))
            top3 = wd3["rulers"][r3]["top_tid"]

            def heir_fixture(w_, court_, tag):
                rr = wd3["court_ruler"].get(court_) or r3
                tp = (w3.cp._world_rulers(w3.conn)["rulers"].get(rr) or {}).get("top_tid")
                h = w_.soul(tag, court_, traits=("Ambitious", "Schemer"), intrigue=14, martial=4)
                if tp:
                    w_.heir(h, tp, 1)
                    w_.rival(h, rr)
                return h
            seated_plot = None
            if seat:
                ldx, tgx = w3.soul("sx", seat), w3.soul("sy", seat)
                w3.rival(ldx, tgx)
                seated_plot = w3.mkplot("kill", "poison", ldx, tgx, seat, strength=60, state="brewing",
                                        started=(w3.d0 - 30) * 1440 + 800, ripe=(w3.d0 + 400) * 1440)
                heir_fixture(w3, seat, "sh")
            cx_leader = w3.soul("cx", c3)
            cx_target = w3.soul("cy", c3)
            w3.rival(cx_leader, cx_target)
            plain_plot = w3.mkplot("kill", "poison", cx_leader, cx_target, c3, strength=60, state="brewing",
                                   started=(w3.d0 - 30) * 1440 + 800, ripe=(w3.d0 + 400) * 1440)
            heir_c = heir_fixture(w3, c3, "ch")
            w3.only_courts(*(x for x in (seat, c3) if x))
            keep = (w3.cp.P_START_BASE, w3.cp.P_START_MAX)
            w3.cp.P_START_BASE, w3.cp.P_START_MAX = 9.0, 1.0
            try:
                d_a = w3.d0 + 1
                w3.run(d_a, d_a + 14)
            finally:
                w3.cp.P_START_BASE, w3.cp.P_START_MAX = keep
            stepped = (w3.plot(plain_plot) or {}).get("last_step_min") or 0
            check("F3.1 (control) in an ordinary court the same plot IS stepped and the same heir DOES begin one",
                  stepped > (w3.d0 - 30) * 1440 + 800 and (w3.plot(plain_plot) or {}).get("state") == "brewing"
                  and w3.plots.plots_of(w3.conn, heir_c, roles=("leader",), active_only=False),
                  f"stepped={stepped} {w3.plot(plain_plot)}")
            if seat:
                sp = w3.plot(seated_plot)
                check("F3.2 the player's SEAT is never stepped: its plot untouched, and the ambitious heir "
                      "there begins nothing even with the die made certain",
                      sp["state"] == "brewing" and int(sp["last_step_min"] or 0) <= int(sp["started_min"]),
                      str(sp))
                led_seat = [p for p in w3.plots.plots_at_court(w3.conn, seat, include_ended=True)
                            if p["id"] != seated_plot]
                check("F3.3 ... no new plot was begun at the player's seat", not led_seat, str(led_seat))
            # the live bubble
            drama_engine.BUBBLE_FORT["id"] = c3
            try:
                st_before = (w3.plot(plain_plot) or {}).get("last_step_min")
                w3.cp.P_START_BASE, w3.cp.P_START_MAX = 9.0, 1.0
                heir_b = heir_fixture(w3, c3, "cb")
                w3.run(w3.d0 + 20, w3.d0 + 34)
                st_after = (w3.plot(plain_plot) or {}).get("last_step_min")
                led_b = w3.plots.plots_of(w3.conn, heir_b, roles=("leader",), active_only=False)
            finally:
                w3.cp.P_START_BASE, w3.cp.P_START_MAX = keep
                drama_engine.BUBBLE_FORT["id"] = None
            check("F3.4 the fort the live scene is playing in (BUBBLE_FORT) is not stepped and begins nothing",
                  st_before == st_after and not led_b, f"{st_before} -> {st_after}; led={led_b}")
            # the lord stands in it
            home_edge = _one(w3.conn, "MATCH (p:Character {id: $p})-[:LOCATED_IN]->(l:LocationNode) RETURN l.id",
                             {"p": w3.player})
            w3.conn.execute("MATCH (p:Character {id: $p})-[r:LOCATED_IN]->(:LocationNode) DELETE r", {"p": w3.player})
            w3.conn.execute("MATCH (p:Character {id: $p}), (l:LocationNode {id: $l}) CREATE (p)-[:LOCATED_IN]->(l)",
                            {"p": w3.player, "l": c3})
            _pl, ex2 = w3.cp.excluded_forts(w3.conn)
            st_b2 = (w3.plot(plain_plot) or {}).get("last_step_min")
            w3.run(w3.d0 + 40, w3.d0 + 54)
            st_a2 = (w3.plot(plain_plot) or {}).get("last_step_min")
            check("F3.5 the fort the LORD stands in (his LOCATED_IN) is excluded and not stepped",
                  c3 in ex2 and st_b2 == st_a2, f"{c3 in ex2} {st_b2} -> {st_a2}")
            w3.conn.execute("MATCH (p:Character {id: $p})-[r:LOCATED_IN]->(:LocationNode) DELETE r", {"p": w3.player})
            if home_edge:
                w3.conn.execute("MATCH (p:Character {id: $p}), (l:LocationNode {id: $l}) "
                                "CREATE (p)-[:LOCATED_IN]->(l)", {"p": w3.player, "l": home_edge[0]})
            w3.run(w3.d0 + 60, w3.d0 + 74)
            st_c = (w3.plot(plain_plot) or {}).get("last_step_min")
            check("F3.6 (control) the moment he rides out the plot is stepped again", (st_c or 0) > (st_a2 or 0),
                  f"{st_a2} -> {st_c}")
        finally:
            w3.close()

        # ---- F4. Speed of Word: a stranger's death is no news; a father's is --------------------
        father = w.soul("fp", court, age=55, health=8, martial=0)
        w.conn.execute("MATCH (a:Character {id: $a}), (b:Character {id: $b}) CREATE (a)-[:IS_PARENT_OF]->(b)",
                       {"a": father, "b": w.player})
        sibling = father
        stranger = w.soul("fz2", court, health=8, martial=0)
        victims = {"sibling": sibling, "stranger": stranger}
        for name, vic in victims.items():
            for tryn in range(8):
                la = w.soul("fa", court, martial=20, traits=("Brave",))
                ra = w.soul("fr", court, martial=18, roles=["Guard"], noble=False)
                pk = w.mkplot("kill", "blade", la, vic, court, members=[(ra, "recruit", "guard")],
                              strength=95, state="ripe")
                sw_log.clear()
                rb = out.resolve_strike(w.conn, w.plot(pk), w.members(pk), w.ctx(court, ruler, 0, wd), w.d0 + 30 + tryn)
                if rb.get("ok") and rb.get("dead"):
                    break
                if w.dead(vic):
                    break
            victims[name] = (vic, [x for x in sw_log if x[0] == "death" and vic in x[1]], w.dead(vic))
        sib, str_ = victims["sibling"], victims["stranger"]
        check("F4.0 (staging) both men were killed by the blade strike", sib[2] and str_[2],
              f"sibling dead={sib[2]} stranger dead={str_[2]}")
        note(f"F4: death word for the father -> {sib[1]}; for the stranger -> {str_[1]}")
        check("F4.1 the death of the player's FATHER goes out as word (kin tie: a letter / bearer is queued)",
              any(x[2] for x in sib[1]), str(sib[1]))
        check("F4.2 an untied stranger's death queues NOTHING for the player (far_sender finds no tie)",
              not any(x[2] for x in str_[1]), str(str_[1]))
    finally:
        plot_strike._send_word_safe = real_send
        word.send_word = real_sw
        drama_engine.BUBBLE_FORT["id"] = None
        w.close()


# ======================================================================================
# C. CATCH-UP EQUIVALENCE: N single daily passes == one N-day jump
# ======================================================================================
def _eq_world(tag, p0=32.0):
    """A world copy staged with: a ripe dues plot by a vassal ruler against his liege (the strike lifts the
    liege's realm pressure from 32 to 36, across the 35 line), at the vassal's court C1; an heir at the
    liege's court C2 whose motive against his lord crosses the plot threshold only at pressure >= 35;
    a heir-and-rival kill plot being willed at C1; and a ripe skim and slander plot besides.
    Returns (World, info dict) or (World, None)."""
    from db import lieges, officer_missions as om, finance_engine as fe
    from db.off_screen_engine import h01 as H
    w = World(tag)
    cp = w.cp
    wd = cp._world_rulers(w.conn)
    _pl, ex = cp.excluded_forts(w.conn)
    pair = None
    for c1, v in sorted(wd["court_ruler"].items()):
        lg = wd["liege_of"].get(v, "")
        if not lg or c1 in ex or wd["rulers"][v]["player"] or (wd["rulers"].get(lg) or {}).get("player"):
            continue
        c2s = [c for c, r in sorted(wd["court_ruler"].items()) if r == lg and c not in ex and c != c1]
        li = wd["rulers"].get(lg) or {}
        if not c2s or not li.get("tids") or li["top_tid"] != sorted(li["tids"])[0]:
            continue
        if not om.seat_holder(w.conn, lg, "spymaster"):
            continue
        pair = (c1, v, lg, c2s[0])
        break
    if not pair:
        return w, None
    c1, v, lg, c2 = pair
    ltop = wd["rulers"][lg]["top_tid"]
    w.only_courts(c1, c2)
    w.conn.execute("MATCH (c:Character {id: $c}) SET c.visible_traits = ['Schemer'], c.hidden_traits = [], "
                   "c.values = [], c.intrigue = 20", {"c": v})
    w.conn.execute("MATCH (c:Character {id: $c}) SET c.visible_traits = [], c.hidden_traits = [], "
                   "c.values = [], c.intrigue = 0", {"c": lg})
    spy = om.seat_holder(w.conn, lg, "spymaster")
    w.set_skill(spy, intrigue=0)
    _set_opinion(w.conn, v, lg, -80)
    st = fe._load_state(w.conn)
    st.setdefault("pressure", {})[ltop] = {"v": float(p0)}
    fe._save_state(w.conn, st)
    d1 = w.next_day(c1, w.d0 + 1)
    pid = ""
    for variant in range(400):
        started = (w.d0 - 40) * 1440 + 800 + variant
        cand = w.plots.mint_id("undermine", "dues", v, lg, started)
        if H(f"cplot_dues|{cand}|{d1}") < 0.88 and all(H(f"cplot_leak|{cand}|{v}|{(d1 + 7 * k) // 7}") > 0.2
                                                      for k in range(0, 9)):
            pid = w.mkplot("undermine", "dues", v, lg, c1, strength=40, state="ripe", started=started)
            break
    # the heir at the liege's court: 24 + 5 = 29 (< 30) until the realm's pressure reaches 35
    x = w.soul("xa", c2, traits=("Paranoid",), intrigue=6)
    w.heir(x, ltop, 1)
    # a kill plot being willed at the vassal's court
    h = w.soul("xh", c1, traits=("Ambitious", "Schemer"), intrigue=14, martial=4)
    vt = wd["rulers"][v]["top_tid"]
    w.heir(h, vt, 1)
    w.rival(h, v)
    return w, {"c1": c1, "c2": c2, "v": v, "lg": lg, "ltop": ltop, "pid": pid, "x": x, "d1": d1, "spy": spy}


def _signature(w):
    c = w.conn
    sig = {}
    sig["plots"] = sorted(tuple(r) for r in _rows(
        c, "MATCH (p:PlotNode) RETURN p.id, p.kind, p.aim, p.state, p.strength, p.secrecy, p.last_step_min, "
           "p.leader_id, p.target_id, p.court_id, p.ripe_min ORDER BY p.id"))
    sig["members"] = sorted(tuple(r) for r in _rows(
        c, "MATCH (m:Character)-[r:IN_PLOT]->(p:PlotNode) RETURN p.id, m.id, r.role, r.job ORDER BY p.id, m.id"))
    sig["deeds"] = sorted(str(r[0]) for r in _rows(c, "MATCH (d:Deed) WHERE d.id STARTS WITH 'deed_' RETURN d.id"))
    sig["deed_kinds"] = sorted(str(r[0]) for r in _rows(c, "MATCH (d:Deed) RETURN d.kind"))
    sig["dead"] = sorted(str(r[0]) for r in _rows(c, "MATCH (x:Character) WHERE coalesce(x.is_dead, false) RETURN x.id"))
    sig["prisoners"] = sorted(str(r[0]) for r in _rows(c, "MATCH (x:Character)-[:PRISONER_OF]->(:TitleNode) RETURN x.id"))
    sig["council"] = sorted(tuple(r) for r in _rows(
        c, "MATCH (x:Character) WHERE coalesce(x.council_of, '') <> '' RETURN x.id, x.council_of"))
    from db import finance_engine as fe
    fs = fe._load_state(c)
    sig["withheld"] = json.dumps(fs.get("plot_withheld_dues"), sort_keys=True)
    sig["pressure"] = json.dumps({k: round(float((v or {}).get("v", 0)), 2) for k, v in (fs.get("pressure") or {}).items()},
                                 sort_keys=True)
    sig["gold"] = w.gold_total()
    sig["cursor"] = _one(c, "MATCH (g:GameState) RETURN g.court_plots_day")[0]
    return sig


def _eq_run(tag, p0):
    """Run the staged world over 56 days both ways. -> dict."""
    results = {}
    for mode in ("single", "jump"):
        w, inf = _eq_world(tag + mode[0], p0)
        cp = w.cp
        keep = (cp.P_START_BASE, cp.P_START_MAX)
        try:
            if inf is None or not inf["pid"]:
                return {"staged": False, "info": inf}
            cp.P_START_BASE, cp.P_START_MAX = 9.0, 1.0       # the die made certain: only motive decides a start
            d_from = inf["d1"]
            w.run(d_from, d_from + 8 * 7, single=(mode == "single"))
            results[mode] = _signature(w)
            results[mode + "_x"] = w.plots.plots_of(w.conn, inf["x"], roles=("leader",), active_only=False)
            results[mode + "_dues"] = (w.plot(inf["pid"]) or {}).get("state")
        finally:
            cp.P_START_BASE, cp.P_START_MAX = keep
            w.close()
    results["staged"] = True
    return results


def _diff_text(s1, s2):
    diffs = [k for k in s1 if s1[k] != s2[k]]

    def one(k):
        a, b = s1[k], s2[k]
        if isinstance(a, list) and isinstance(b, list):
            only_a = [x for x in a if x not in b][:3]
            only_b = [x for x in b if x not in a][:3]
            return f"{k}: only in the single-day run {only_a}; only in the jump {only_b}"
        return f"{k}: single={str(a)[:120]} jump={str(b)[:120]}"
    return diffs, "; ".join(one(k) for k in diffs[:4])


def section_c():
    print("\nC. catch-up equivalence", flush=True)
    # (a) the control: the realm's pressure stays far below the 35 line, nothing reads it
    ctl = _eq_run("cc", 10.0)
    check("C.0 (staging) a vassal court, its liege's own court, a ripe dues plot whose dice pass", ctl["staged"],
          str(ctl.get("info")))
    if not ctl["staged"]:
        return
    diffs, txt = _diff_text(ctl["single"], ctl["jump"])
    check("C.1 the dues strike really happened in both copies, and the willed kill plot began in both",
          ctl["single_dues"] == "succeeded" and ctl["jump_dues"] == "succeeded"
          and len(ctl["single"]["plots"]) >= 2, f"{ctl['single_dues']} {ctl['jump_dues']}")
    check("C.2 EQUIVALENCE (control, pressure far below 35): 56 single daily passes and one 56-day jump leave the "
          "same plots (state, strength, secrecy, last step), members, deeds, dead, prisoners, council seats, "
          "withheld-dues store, pressures, coin and cursor", not diffs, txt)
    # (b) the trap: the strike lifts the pressure across 35 and a heir's motive reads it
    trap = _eq_run("ct", 32.0)
    check("C.3 (staging) the trap run is staged", trap["staged"], str(trap.get("info")))
    if not trap["staged"]:
        return
    diffs, txt = _diff_text(trap["single"], trap["jump"])
    check("C.4 EQUIVALENCE (the +4 pressure the window's own dues strike writes crosses 35): N single passes and "
          "one N-day jump still leave the same world", not diffs and trap["single_dues"] == trap["jump_dues"],
          txt + " || court_plots.daily_pass loads finance_engine._load_state ONCE per call (fin_state, before the "
                "day loop) and never refreshes it, so a jump never sees the pressure that its own dues strike "
                "wrote and a liege's heir whose motive reads it stays quiet")
    check("C.5 ... in particular the liege's heir, whose motive against his lord crosses the plot threshold only "
          "once the pressure is past 35, leads a plot in both copies or in neither",
          bool(trap["single_x"]) == bool(trap["jump_x"]),
          f"single: {[p['id'] for p in trap['single_x']]}  jump: {[p['id'] for p in trap['jump_x']]}")


SECTIONS = [("A", section_a), ("B", section_b), ("C", section_c), ("D", section_d), ("E", section_e),
            ("F", section_f)]


def main():
    only = os.environ.get("CPP_ONLY", "")
    for tag, fn in SECTIONS:
        if only and tag not in only:
            continue
        try:
            fn()
        except Exception:
            import traceback
            traceback.print_exc()
            FAILED.append(f"{tag} crashed")
    print(f"\n{len(PASSED)} passed, {len(FAILED)} failed")
    sys.exit(1 if FAILED else 0)


if __name__ == "__main__":
    main()
