"""
conversion_mission_probe.py - THE CHAPLAIN'S CONVERSION MISSIONS (conversion epic V2:
db/conversion_missions.py, borrowed from db/officer_missions.py).

On a world COPY, with its own cast minted:
  A. ELIGIBILITY. convert_county: a foreign county of another faith, a VASSAL's county of another faith;
     never an own-faith county; convert_court: a ruler of another faith, never one of the lord's own;
     an atheist lord (secret_only: no clergy) is refused both ways, in the target lists, in start_mission
     and in the book.
  B. THE CONTEST. The faith terms over the table's: host fervour, host stance (CLOSED resists), the
     PREACHER's stance (proselytizing +, closed - , never forbidden), a woman at a female_rulers 'no'
     court (a penalty AND a higher capture risk).
  C. THE ROAD. The player's chaplain rides a real mounted road and stays (physical), is away, one matter
     per councillor, due = road + work; recalled by post mid-sermon, nothing is converted.
  D. THE COUNTY. A success turns a SHARE of the commoners with the faith re-priced (religion.reprice_faith
     ledger); never a Zealous soul, a cleric, a councillor; a partial turns a few; a failure turns none and
     costs the host's regard; word on return.
  E. THE COURT. Household and courtiers turn (Zealous resist); the RARE top result wins the ruler
     (never a Zealous one, never the player); he decides in his own turn by RULE whether his realm follows
     (a pending record, STATE_RELIGION of his titles through set_state_faith), Zealous never.
  F. THE CATCH. A preacher is taken as a 'heretic' (not a spy); a host at war shuts its gates; a chaplain
     dead abroad ends 'failed'.
  G. THE AI. Proselytizing faiths send theirs from their OWN helper (own cap, own cursor; ai_month's
     cursor, AI_MONTH_CAP and ai_missions_last untouched); a closed or atheist ruler sends none; an AI
     chaplain bound for the PLAYER'S court rides a real road to it, is seen, and may be taken by the
     player's watch unless he preaches the player's own faith.
  H. THE SEAT. A ruler whose faith (or realm's) changes loses a chaplain the faith bars by sex - on
     declare_realm_faith and in the monthly sweep; one the faith allows stays.

    backend\\.venv\\Scripts\\python.exe backend\\db\\run_probes.py --probe conversion_mission_probe
"""
import datetime
import os
import shutil
import sys
import tempfile

_HERE = os.path.dirname(os.path.abspath(__file__))
_BACKEND = os.path.dirname(_HERE)
if _BACKEND not in sys.path:
    sys.path.insert(0, _BACKEND)

if not os.environ.get("SOVEREIGN_WORLD_DIR") and not os.environ.get("SOVEREIGN_PROBE_SRC_DB"):
    print("REFUSING to run: SOVEREIGN_WORLD_DIR unset - use run_probes.py "
          "(the live world must never be opened by a probe).")
    sys.exit(2)
os.environ.setdefault("SOVEREIGN_NO_LLM", "1")

import tick_engine  # noqa: E402
from db import probe_harness as ph  # noqa: E402

PASSED, FAILED = [], []


def check(name, cond, detail=""):
    (PASSED if cond else FAILED).append(name)
    print(("PASS " if cond else "FAIL ") + name + (f" - {detail}" if detail and not cond else ""),
          flush=True)


def rows(conn, q, p=None):
    return ph.rows(conn, q, p)


def one(conn, q, p=None):
    r = rows(conn, q, p)
    return r[0] if r else None


_N = [0]
_REAL = {}


def run(conn):
    try:
        _run(conn)
    finally:                                   # the keyed dice are never left forced
        if "h01" in _REAL:
            from db import officer_missions as _om, conversion_missions as _cm
            _om.h01 = _cm.h01 = _REAL["h01"]


def main():
    work = tempfile.mkdtemp(prefix="conversion_mission_probe_",
                            dir=os.environ.get("SOVEREIGN_PROBE_WORK_DIR") or None)
    db = conn = None
    try:
        src = ph.resolve_src_db()
        if not os.path.exists(src):
            check("source world exists", False, f"no world at {src}")
        else:
            db, conn = ph.open_world(ph.fresh_world(work, src, "conversion_mission_probe"))
            ph.assert_single_identity()
            run(conn)
    except Exception as e:
        import traceback
        traceback.print_exc()
        check("probe ran without crashing", False, str(e))
    finally:
        if db is not None:
            ph.close_world(db, conn)
        shutil.rmtree(work, ignore_errors=True)
    print(f"\n{len(PASSED)} passed, {len(FAILED)} failed")
    for f in FAILED:
        print(f"  FAILED: {f}")
    return 1 if FAILED else 0


def _run(conn):
    from db import officer_missions as om, conversion_missions as cm, religion, finance_engine as fe
    from db import religion_catalog as catalog, religion_mechanics as rm, noble_travel as nt
    from db import dungeon as dg, journey_runtime as jr, war_engine as we, lieges, council_engine as ce
    from db import diplomacy as dp
    from db.placeholder_generator import insert_placeholder_char
    from db.travel_routing import RouteEngine

    locations = ph.wire(conn)
    import travel_api
    engine = RouteEngine(conn)
    nt.configure(conn, engine)
    travel_api.configure(conn, engine, set_room=locations.__setitem__, enrich=lambda cid: None)
    try:
        dg.ensure_schema(conn)
    except Exception as exc:
        print(f"dungeon schema: {exc}")
    pid = lieges.player_id(conn)
    _p, top, _k = we._player_war_title(conn)
    day = dp._today(conn)
    check("0 substrate: the lord and his seal", bool(pid and top), f"{pid} {top}")
    if not (pid and top):
        return
    conn.execute("MATCH (t:TitleNode {id: $t}) SET t.gold = 1000000", {"t": top})

    # ---- helpers -------------------------------------------------------------------------------
    def mint(gender, tag, noble=False, roles=None, traits=None, fort=None, faith=None):
        _N[0] += 1
        cid = f"ch_conv{_N[0]:05x}"
        insert_placeholder_char(conn, cid, f"{tag} {_N[0]}", datetime.date(1020, 3, 1), gender,
                                is_noble=noble, roles=roles or ["Resident"])
        if traits:
            conn.execute("MATCH (c:Character {id: $c}) SET c.visible_traits = $t",
                         {"c": cid, "t": list(traits)})
        if fort:
            conn.execute("MATCH (c:Character {id: $c})-[r:LOCATED_IN]->(:LocationNode) DELETE r", {"c": cid})
            conn.execute("MATCH (c:Character {id: $c}), (l:LocationNode {id: $l}) CREATE (c)-[:LOCATED_IN]->(l)",
                         {"c": cid, "l": fort})
        if faith:
            religion.follow(conn, cid, faith)
        return cid

    def faith_of(cid):
        return catalog.resolve_id(religion.religion_of(conn, cid)[0] or "")

    def state_faith(tid):
        return religion.state_religion_of_title(conn, tid)

    def set_op(a, b, v):
        conn.execute("MATCH (x:Character {id: $a})-[r:OPINION_OF]->(y:Character {id: $b}) DELETE r",
                     {"a": a, "b": b})
        conn.execute("MATCH (x:Character {id: $a}), (y:Character {id: $b}) "
                     "CREATE (x)-[:OPINION_OF {score: $s}]->(y)", {"a": a, "b": b, "s": int(v)})

    def opinion(a, b):
        r = one(conn, "MATCH (x:Character {id: $a})-[r:OPINION_OF]->(y:Character {id: $b}) RETURN r.score",
                {"a": a, "b": b})
        return int(r[0]) if r else 0

    def fstate():
        return fe._load_state(conn)

    def mis(mid):
        return next((x for x in fstate()["missions"] if x["id"] == mid), None)

    def step(d, st=None):
        s = st if st is not None else fe._load_state(conn)
        s["mission_month"] = om._month_key(d)          # no monthly pass unasked
        out = om.daily_step(conn, s, d)
        if st is None:
            fe._save_state(conn, s)
        return out

    def land(mid, d):
        js = tick_engine._load_journeys()
        j = next((x for x in js if nt._mission_of(x) == mid), None)
        if j is None:
            return None
        jr.arrive_party(conn, j, None, [])
        tick_engine._save_journeys([x for x in js if x is not j])
        if str(j.get("kind")) == "npc_visit":
            nt.on_arrival(conn, j, [], d)
        else:
            nt.on_return_arrival(conn, j, [])
        return j

    # the keyed dice are forced where an outcome must be pinned; everything else stays keyed
    real_h01 = om.h01
    _REAL["h01"] = real_h01
    FORCE = {}
    try:
        religion.ensure_religions(conn)
    except Exception as exc:
        print(f"ensure_religions: {exc}")
    try:
        om.register_kinds()
    except Exception as exc:
        print(f"register_kinds: {exc}")

    def fake_h01(key):
        for pre, val in FORCE.items():
            if key.startswith(pre[0]) and key.endswith(pre[1]):
                return val
        return real_h01(key)

    def force(spec):
        """spec: {(key prefix, key suffix): value}, the first matching rule wins."""
        FORCE.clear()
        FORCE.update(spec)
        om.h01 = fake_h01
        cm.h01 = fake_h01

    def unforce():
        FORCE.clear()
        om.h01 = real_h01
        cm.h01 = real_h01

    def clear_missions():
        st = fstate()
        st["missions"] = []
        st["tidings"] = []
        st.pop("conversion", None)
        fe._save_state(conn, st)

    # ---- the cast ------------------------------------------------------------------------------
    clear_missions()
    religion.follow(conn, pid, "rel_catholic")
    chap = om.seat_holder(conn, pid, "chaplain")
    if not chap:
        chap = mint("Male", "Chaplain", roles=["Chaplain"], fort=ph.world_ids(conn)[1], faith="rel_catholic")
        conn.execute("MATCH (c:Character {id: $c}) SET c.council_of = $p", {"c": chap, "p": pid})
    chap_gender = one(conn, "MATCH (c:Character {id: $c}) RETURN c.gender", {"c": chap})[0]
    conn.execute("MATCH (c:Character {id: $c}) SET c.gender = 'Male', c.is_dead = false", {"c": chap})
    # Stage chap openly as rel_catholic (matching pid): conversion.ask (40d88d6f) requires the
    # asking chaplain to openly profess the faith he preaches, with no secret faith.
    religion.follow(conn, chap, "rel_catholic")
    conn.execute("MATCH (c:Character {id: $c})-[r:SECRETLY_FOLLOWS]->(:ReligionNode) DELETE r", {"c": chap})
    g = om._graph(conn)
    own = set()
    for t in om._held_titles(conn, pid):
        own.update(om._subtree(g, t))
    own_locs = {g["loc"][t] for t in own if t in g["loc"]}
    near = om._reach(g, own_locs, cm.COUNTY_REACH)
    foreign = [t for t in sorted(g["loc"]) if g["holder"].get(t) and g["holder"][t] != pid
               and g["loc"][t] in near and t not in own]
    vassal = [t for t in sorted(own) if t in g["loc"] and g["holder"].get(t) and g["holder"][t] != pid]
    check("0b the world offers three foreign counties in reach", len(foreign) >= 3, str(len(foreign)))
    if len(foreign) < 3:
        return
    T1, T2, T3 = foreign[0], foreign[1], foreign[2]
    religion.set_state_faith(conn, T1, "rel_norse")          # closed
    religion.set_state_faith(conn, T2, "rel_orthodox")       # proselytizing
    religion.set_state_faith(conn, T3, "rel_catholic")       # the lord's own
    V1 = vassal[0] if vassal else None
    if V1 is None:
        # none in this world: make one - a far county (outside every reach) whose count answers to the lord
        V1 = next((t for t in sorted(g["loc"]) if g["holder"].get(t) and g["holder"][t] != pid
                   and g["loc"][t] not in near and t not in own and t not in g["liege"]), None)
        if V1:
            conn.execute("MATCH (a:TitleNode {id: $a}), (b:TitleNode {id: $b}) "
                         "CREATE (a)-[:DE_FACTO_VASSAL_OF]->(b)", {"a": V1, "b": top})
            conn.execute("MATCH (a:TitleNode {id: $a}) SET a.independent_since = 0", {"a": V1})
    if V1:
        religion.set_state_faith(conn, V1, "rel_sunni")
    else:
        print("NOTE: no vassal county could be made in this world - the vassal case is not checked")
    realms = om._realm_targets(conn, pid, "convert_court", g, {"missions": []}, day)
    check("0c the world offers two other realms", len(realms) >= 2, str(len(realms)))
    if len(realms) < 2:
        return
    R1, R2 = realms[0], realms[1]
    religion.follow(conn, R1["ruler"], "rel_norse")
    religion.follow(conn, R2["ruler"], "rel_catholic")
    for r_ in (R1["ruler"], R2["ruler"]):
        conn.execute("MATCH (c:Character {id: $c}) SET c.visible_traits = []", {"c": r_})
    state = fstate()
    g = om._graph(conn)

    # =========================================================================================
    print("\nA. eligibility")
    cty = {t["id"]: t for t in om.eligible_targets(conn, pid, "convert_county", top, day, g=g, state=state)}
    check("A1 a foreign county of another faith is offered (closed and proselytizing both)",
          T1 in cty and T2 in cty, str(sorted(cty)[:6]))
    check("A2 a county of the lord's OWN faith is refused", T3 not in cty)
    if V1:
        check("A3 his VASSAL's county of another faith is offered", V1 in cty)
    check("A4 an entry names the faith to be turned and its scope",
          cty.get(T1, {}).get("faith") == "rel_norse" and cty[T1].get("scope") == "county"
          and cty[T1].get("faith_name") and cty[T1].get("ruler_name") is not None)
    crt = {t["id"]: t for t in om.eligible_targets(conn, pid, "convert_court", top, day, g=g, state=state)}
    check("A5 a ruler of another faith is a court to preach at; one of his own faith is not",
          R1["id"] in crt and R2["id"] not in crt, f"{R1['id']} {R2['id']}")
    check("A6 a court entry carries the ruler's faith",
          crt.get(R1["id"], {}).get("faith") == "rel_norse" and crt[R1["id"]].get("scope") == "court")
    # the atheist lord
    religion.follow(conn, pid, "rel_atheism")
    ec = om.eligible_targets(conn, pid, "convert_county", top, day, g=g, state=state)
    ed = om.eligible_targets(conn, pid, "convert_court", top, day, g=g, state=state)
    r0 = om.start_mission(conn, pid, top, "convert_county", chap, T1, day)
    book = om.council_book(conn, pid, day)
    seat = next((s for s in book["seats"] if s["seat"] == "chaplain"), {})
    conv = {x["kind"]: x for x in seat.get("missions", [])}
    check("A7 an atheist lord has no preacher to send: no targets, start refused, the book says why",
          ec == [] and ed == [] and not r0.get("ok") and "clergy" in r0.get("reason", "")
          and all(not conv.get(k, {}).get("available", True) for k in om.CONVERSION_KINDS)
          and "clergy" in conv.get("convert_county", {}).get("why_not", ""),
          f"{r0} {conv.get('convert_county')}")
    religion.follow(conn, pid, "rel_catholic")
    book = om.council_book(conn, pid, day)
    seat = next((s for s in book["seats"] if s["seat"] == "chaplain"), {})
    conv = {x["kind"]: x for x in seat.get("missions", [])}
    check("A8 the book offers both kinds to the chaplain, targets carrying faith and odds",
          set(om.CONVERSION_KINDS) <= set(conv) and conv["convert_county"]["available"]
          and conv["convert_county"]["travel"]
          and any(t.get("faith") and t.get("odds") for t in conv["convert_county"]["targets"])
          and any(t.get("scope") == "court" for t in conv["convert_court"]["targets"]),
          str({k: (v["available"], v["why_not"]) for k, v in conv.items()}))
    check("A9 sanctify_cause is untouched (still the chaplain's, no travel)",
          "sanctify_cause" in conv and not conv["sanctify_cause"]["travel"])

    # =========================================================================================
    print("\nB. the contest")

    def cx(kind, tid, officer=chap, owner=pid, **extra):
        m = {"kind": kind, "officer_cid": officer, "owner_pid": owner, "target_tid": tid}
        m.update(extra)
        return om.contest(conn, m, None, om._graph(conn))

    cN, cO = cx("convert_county", T1), cx("convert_county", T2)
    check("B1 the contest carries the faith terms over the table's",
          all(k in cN["terms"] for k in ("skill", "opinion", "host_fervour", "host_stance",
                                         "preacher_stance")) and 0.05 <= cN["p"] <= 0.95
          and cN["word"] in [w for _e, w in om.ODDS_WORDS], str(cN["terms"]))
    check("B2 a CLOSED host faith resists more; a proselytizing one does not",
          cN["terms"]["host_stance"] == -cm.HOST_CLOSED and cO["terms"]["host_stance"] == 0.0)
    check("B3 a proselytizing preacher's faith preaches better",
          cN["terms"]["preacher_stance"] == cm.PREACHER_STANCE)
    religion.follow(conn, pid, "rel_norse")
    cC = cx("convert_county", T2)
    religion.follow(conn, pid, "rel_catholic")
    check("B4 a CLOSED faith's missionary preaches worse - but is not forbidden",
          cC["terms"]["preacher_stance"] == -cm.PREACHER_STANCE and cC["p"] < cO["p"], str(cC["terms"]))
    cur = one(conn, "MATCH (r:ReligionNode {id: 'rel_norse'}) RETURN coalesce(r.fervor, 50)")[0]
    conn.execute("MATCH (r:ReligionNode {id: 'rel_norse'}) SET r.fervor = 95")
    hot = cx("convert_county", T1)
    conn.execute("MATCH (r:ReligionNode {id: 'rel_norse'}) SET r.fervor = $f", {"f": int(cur)})
    check("B5 a hot host faith resists (fervour 95 against the faith's usual)",
          hot["terms"]["host_fervour"] < cN["terms"]["host_fervour"]
          or (int(cur) >= 95 and hot["terms"]["host_fervour"] == cN["terms"]["host_fervour"]),
          f"{hot['terms']['host_fervour']} {cN['terms']['host_fervour']}")
    # a woman preacher at a court that bars women rulers
    no_faith = next((rid for rid, e in catalog.CATALOG.items()
                     if (e.get("doctrine") or {}).get("female_rulers") == "no"
                     and not e.get("legacy") and not e.get("secret_only")), None)
    check("B6 the catalogue has a faith whose female_rulers is 'no'", bool(no_faith))
    if no_faith:
        religion.set_state_faith(conn, T2, no_faith)
        man = cx("convert_county", T2)
        conn.execute("MATCH (c:Character {id: $c}) SET c.gender = 'Female'", {"c": chap})
        woman = cx("convert_county", T2)
        woman_ok = cx("convert_county", T1)          # Norse: female_rulers is not 'no'
        conn.execute("MATCH (c:Character {id: $c}) SET c.gender = 'Male'", {"c": chap})
        religion.set_state_faith(conn, T2, "rel_orthodox")
        check("B7 a woman preaching at a 'no' court: a contest penalty and a higher capture risk",
              woman["terms"].get("female_preacher") == -cm.FEMALE_PENALTY
              and "female_preacher" not in man["terms"] and woman["p"] < man["p"]
              and abs((woman["disc"] - man["disc"]) - cm.DISC_FEMALE) < 1e-6,
              f"{woman['terms']} disc {woman['disc']} vs {man['disc']}")
        check("B8 ... and none where the host faith does not bar her",
              "female_preacher" not in woman_ok["terms"])
    set_zeal = rows(conn, "MATCH (c:Character)-[:HOLDS_TITLE]->(t:TitleNode {id: $t}) RETURN c.id ORDER BY c.id",
                    {"t": T1})
    if set_zeal:
        holder = set_zeal[0][0]
        old_vt, old_ht = one(conn, "MATCH (c:Character {id: $c}) RETURN c.visible_traits, c.hidden_traits",
                             {"c": holder})
        # the baseline host must not already be Zealous (a world-given trait would hide the rise)
        conn.execute("MATCH (c:Character {id: $c}) SET c.visible_traits = [], c.hidden_traits = []", {"c": holder})
        ch0 = cx("convert_county", T1)
        conn.execute("MATCH (c:Character {id: $c}) SET c.visible_traits = ['Zealous']", {"c": holder})
        zl = cx("convert_county", T1)
        conn.execute("MATCH (c:Character {id: $c}) SET c.visible_traits = $t, c.hidden_traits = $h",
                     {"c": holder, "t": old_vt or [], "h": old_ht or []})
        check("B9 a Zealous host raises the capture risk", zl["disc"] > ch0["disc"], f"{zl['disc']} {ch0['disc']}")

    # =========================================================================================
    print("\nC. the road (the player's chaplain)")
    from db import titles as titles_mod
    fort1 = titles_mod.county_fort(conn, T1)
    loc1 = g["loc"][T1]
    folk = [mint("Male" if i % 2 else "Female", f"Folk{i}", fort=fort1, faith="rel_norse") for i in range(14)]
    zealot = mint("Male", "Zealot", fort=fort1, faith="rel_norse", traits=["Zealous"])
    priest = mint("Male", "Priest", fort=fort1, faith="rel_norse",
                  roles=[catalog.clergy_title("rel_norse", "parish") or "Priest"])
    councillor = mint("Male", "Councillor", fort=fort1, faith="rel_norse")
    conn.execute("MATCH (c:Character {id: $c}) SET c.council_of = $p", {"c": councillor, "p": pid})
    gent = mint("Male", "Gent", noble=True, fort=fort1, faith="rel_norse")
    obs = mint("Male", "Observer", fort=fort1, faith="rel_norse")
    for f_ in folk:
        set_op(obs, f_, 20)

    r = om.start_mission(conn, pid, top, "convert_county", chap, T1, day)
    check("C1 convert_county starts", r.get("ok"), str(r))
    mid = r.get("id")
    mm = mis(mid) or {}
    js = [j for j in tick_engine._load_journeys() if nt._mission_of(j) == mid]
    check("C2 he rides a real mounted road to the county's own fort, carrying the lord's faith",
          len(js) == 1 and mm.get("road_built") and mm.get("physical") and mm.get("dest_fort") == fort1
          and mm.get("faith") == "rel_catholic" and mm.get("target_cid") == g["holder"].get(T1), str(mm))
    check("C3 due = road + work, the work 14..28 days",
          14 <= mm.get("work_days", 0) <= 28 and mm.get("due_day") == day + mm["road_days"] + mm["work_days"])
    check("C4 he is away (noble_travel.away_cids) and cannot take a second matter",
          chap in nt.away_cids(conn)
          and not om.start_mission(conn, pid, top, "convert_court", chap, R1["id"], day).get("ok")
          and not om.start_mission(conn, pid, top, "sanctify_cause", chap, T1, day).get("ok"))
    check("C5 the same county is not offered twice",
          T1 not in {t["id"] for t in om.eligible_targets(conn, pid, "convert_county", top, day)})
    land(mid, day + mm["road_days"])
    check("C6 he stays at the county's fort as a guest tagged with the mission",
          (nt.errand_of(mid)["visit"] or {}).get("mission_id") == mid)
    rc = om.cancel_mission(conn, pid, mid, day + mm["road_days"] + 1)
    mm = mis(mid) or {}
    check("C7 recalled by POST mid-sermon: the matter stops rolling",
          rc.get("ok") and not rc.get("instant") and mm.get("state") == "recalling", str(rc))
    step(mm["due_day"] + 1)
    mm = mis(mid) or {}
    check("C8 a recalling matter converts nobody at its due day",
          mm.get("state") == "recalling" and all(faith_of(f_) == "rel_norse" for f_ in folk))
    om._turn_home(conn, mm, mm["due_day"] + 1)
    st = fstate()
    for x in st["missions"]:
        if x["id"] == mid:
            x.update(mm)
    fe._save_state(conn, st)
    check("C9 the rider's arrival turns him for home: 'recalled', nobody converted",
          (mis(mid) or {}).get("state") == "recalled" and all(faith_of(f_) == "rel_norse" for f_ in folk))
    nt.drop_errand(mid)
    tick_engine._save_journeys([x for x in tick_engine._load_journeys() if x.get("char_id") != chap])
    clock = [mm["due_day"] + mm.get("road_days", 3) + 40]

    # the word on return is captured at the door (word.send_word)
    from db import word as word_mod
    WORDS = []
    real_send = word_mod.send_word

    def spy_send(*a, **k):
        WORDS.append(k)
        return real_send(*a, **k)
    word_mod.send_word = spy_send

    def run_mission(kind, tid, r_, disc=0.99, who=None):
        """The player's chaplain: start, land, step to the due day with the dice pinned (mission roll
        r_, capture roll disc, no betrayal). Returns the settled mission."""
        clear_missions()
        res = om.start_mission(conn, pid, top, kind, who or chap, tid, clock[0])
        if not res.get("ok"):
            print("  (start failed: %s)" % res)
            return {}
        m_ = mis(res["id"])
        land(res["id"], m_["arrive_day"])
        due = str(m_["due_day"])
        force({("mission|", "|" + due): r_, ("mission|", "|disc"): disc, ("betray|", "|" + due): 0.99})
        step(m_["due_day"])
        unforce()
        m2 = mis(res["id"])
        clock[0] = (m2.get("home_day") or m_["due_day"]) + 30
        nt.drop_errand(res["id"])
        tick_engine._save_journeys([x for x in tick_engine._load_journeys() if x.get("char_id") != chap])
        return m2

    def catholics():
        return {r_[0] for r_ in rows(conn, "MATCH (c:Character)-[:FOLLOWS_RELIGION]->"
                                           "(:ReligionNode {id: 'rel_catholic'}) RETURN c.id")}

    # =========================================================================================
    print("\nD. the county")
    pool = cm.county_souls(conn, loc1, "rel_catholic", "probe")
    check("D0 the pool: every commoner of another faith - never a Zealous soul, a cleric, a councillor, "
          "a gentleman or the lord", set(folk) <= set(pool) and zealot not in pool and priest not in pool
          and councillor not in pool and gent not in pool and pid not in pool, f"{len(pool)} in the pool")
    base = catholics()
    p_here = cx("convert_county", T1)["p"]
    WORDS.clear()
    m2 = run_mission("convert_county", T1, 0.01)
    turned = catholics() - base
    check("D1 a success turns a SHARE of the county's commoners (not all, capped), the count in the mission",
          m2.get("state") == "done" and m2.get("converted") == len(turned) and 1 <= len(turned) <= cm.COUNTY_CAP
          and len(turned) < len(pool), f"{m2.get('state')} {m2.get('result')} turned={len(turned)} pool={len(pool)}")
    check("D2 never a Zealous soul, a cleric, a councillor or a gentleman",
          all(faith_of(x) == "rel_norse" for x in (zealot, priest, councillor, gent)))
    led = _ledger(conn)
    check("D3 each convert's faith ire is re-priced (religion.reprice_faith ledger)",
          all(f_ in led for f_ in list(turned)[:cm.COUNTY_CAP] if len(led) < 30) and bool(led),
          f"{len(turned)} turned, ledger {len(led)}")
    conv_folk = [f_ for f_ in folk if f_ in turned]
    check("D4 a believer of the old faith who knew a convert thinks the less of him",
          not conv_folk or any(opinion(obs, f_) < 20 for f_ in conv_folk),
          str([(f_, opinion(obs, f_)) for f_ in conv_folk[:3]]))
    wd = [w for w in WORDS if w.get("kind") == "conversion"]
    check("D5 the player hears by WORD on return (a plain fact, the chaplain the bearer)",
          len(wd) == 1 and "took up your faith" in wd[0]["facts"][0] and wd[0].get("bearer") == chap,
          str(WORDS))
    check("D5b ... and the council's fixed tiding is in the book",
          any("has borne fruit" in t for t in fstate().get("tidings", [])))
    n_thin = len(_turn(conn, lambda: run_mission("convert_county", T1, p_here * 0.97), catholics))
    n_thick = len(_turn(conn, lambda: run_mission("convert_county", T1, 0.001), catholics))
    check("D6 the count scales with the success margin", n_thick > n_thin >= 1, f"thin {n_thin} thick {n_thick}")
    n_part = len(_turn(conn, lambda: run_mission("convert_county", T1, min(0.99, p_here + 0.05)), catholics))
    check("D7 a partial turns a few (1..3)", 1 <= n_part <= cm.COUNTY_PARTIAL, str(n_part))
    host = g["holder"][T1]
    set_op(host, pid, 0)
    n_fail = len(_turn(conn, lambda: run_mission("convert_county", T1, 0.99), catholics))
    check("D8 a failure turns nobody and costs the host ruler's regard of the lord",
          n_fail == 0 and opinion(host, pid) == cm.FAIL_OPINION, f"{n_fail} {opinion(host, pid)}")

    # =========================================================================================
    print("\nE. the court")
    fort_r = om._seat_fort(conn, R1["ruler"])
    spouse = mint("Female", "Spouse", noble=True, fort=fort_r, faith="rel_norse")
    for a_, b_ in ((R1["ruler"], spouse), (spouse, R1["ruler"])):
        conn.execute("MATCH (p:Character {id: $x}), (q:Character {id: $y}) CREATE (p)-[:MARRIED_TO]->(q)",
                     {"x": a_, "y": b_})
    courtiers = [mint("Male", f"Courtier{i}", noble=True, roles=["Courtier"], fort=fort_r,
                      faith="rel_norse") for i in range(4)]
    zcourt = mint("Male", "ZCourtier", noble=True, roles=["Courtier"], fort=fort_r, faith="rel_norse",
                  traits=["Zealous"])
    kid = mint("Male", "Kid", noble=True, roles=["Courtier"], fort=fort_r, faith="rel_norse")
    conn.execute("MATCH (c:Character {id: $c}) SET c.dob = $d", {"c": kid, "d": datetime.date(1060, 1, 1)})
    house = [spouse] + courtiers
    pool_c = cm.court_souls(conn, R1["ruler"], "rel_catholic", "probe", clock[0])
    check("E0 the court's pool: the spouse and the courtiers - not the ruler, a Zealous courtier or a child",
          set(house) <= set(pool_c) and zcourt not in pool_c and kid not in pool_c
          and R1["ruler"] not in pool_c, str(pool_c))
    held_r = [r_[0] for r_ in rows(conn, "MATCH (c:Character {id: $c})-[:HOLDS_TITLE]->(t:TitleNode) "
                                         "RETURN t.id ORDER BY t.id", {"c": R1["ruler"]})]
    p_court = om.contest(conn, {"kind": "convert_court", "officer_cid": chap, "owner_pid": pid,
                                "target_tid": R1["id"]}, None, om._graph(conn))["p"]
    m2 = run_mission("convert_court", R1["id"], p_court * 0.5)
    turned = [c_ for c_ in house if faith_of(c_) == "rel_catholic"]
    check("E1 a success turns some of the household and courtiers; the ruler himself is not won on an "
          "ordinary one", m2.get("state") == "done" and 1 <= len(turned) <= m2.get("converted")
          and faith_of(R1["ruler"]) == "rel_norse" and not m2.get("ruler_won"), f"{m2}")
    check("E2 Zealous courtiers resist, and a child is not preached to",
          faith_of(zcourt) == "rel_norse" and faith_of(kid) == "rel_norse")
    check("E2b the word on return names the court",
          any(w.get("kind") == "conversion" and "court of" in w["facts"][0] for w in WORDS))
    for c_ in house:
        religion.follow(conn, c_, "rel_norse")
    # review fixes: every mission conversion mints the `converted` deed; only souls AT the seat; enriched
    # souls are ASKED, never silently flipped
    check("E2c a soul the sermon turned has the `converted` deed (every flip goes through convert_soul)",
          bool(turned) and bool(rows(conn, "MATCH (c:Character {id: $c})-[:INVOLVED_IN]->(d:Deed) "
                                           "WHERE d.kind = 'converted' RETURN d.id", {"c": turned[0]})))
    for c_ in house:
        religion.follow(conn, c_, "rel_norse")
    away = om._seat_fort(conn, pid)
    conn.execute("MATCH (c:Character {id: $c})-[r:LOCATED_IN]->(:LocationNode) DELETE r", {"c": spouse})
    conn.execute("MATCH (c:Character {id: $c}), (l:LocationNode {id: $l}) CREATE (c)-[:LOCATED_IN]->(l)",
                 {"c": spouse, "l": away})
    check("E2d a spouse who is NOT at the ruler's seat is not preached to",
          spouse not in cm.court_souls(conn, R1["ruler"], "rel_catholic", "probe", clock[0]))
    conn.execute("MATCH (c:Character {id: $c})-[r:LOCATED_IN]->(:LocationNode) DELETE r", {"c": spouse})
    conn.execute("MATCH (c:Character {id: $c}), (l:LocationNode {id: $l}) CREATE (c)-[:LOCATED_IN]->(l)",
                 {"c": spouse, "l": fort_r})
    # Include souls who reach adult age before the mission's due day (~road + work <= 60d)
    # so every court soul eligible on due_day is enriched and counted in asked_n.
    pool_e = sorted(set(cm.court_souls(conn, R1["ruler"], "rel_catholic", "probe", clock[0]))
                    | set(cm.court_souls(conn, R1["ruler"], "rel_catholic", "probe", clock[0] + 60)))
    conn.execute("MATCH (c:Character) WHERE c.id IN $ids SET c.is_placeholder = false", {"ids": pool_e})
    from db import conversion as _cv
    # (a soul an earlier section's sermon already asked holds that contract still: count only this mission's)
    pre_asked = {c_ for c_ in pool_e if _cv.pair_contracts(conn, chap, c_)}
    m2b = run_mission("convert_court", R1["id"], p_court * 0.5)
    asked_n = len([c_ for c_ in pool_e if c_ not in pre_asked and _cv.pair_contracts(conn, chap, c_)])
    check("E2e ENRICHED court souls are ASKED (a contract each), never silently flipped",
          m2b.get("state") in ("done", "failed") and all(_cv.pair_contracts(conn, chap, c_) for c_ in pool_e if faith_of(c_) == "rel_catholic")
          and asked_n >= 1 and int(m2b.get("asked") or 0) == asked_n, f"{m2b} asked={asked_n}")
    conn.execute("MATCH (c:Character) WHERE c.id IN $ids SET c.is_placeholder = true", {"ids": pool_e})
    for c_ in house:
        conn.execute("MATCH (c:Character {id: $c}) SET c.piety = 50", {"c": c_})
    # the rare top result: the ruler is won (a Cynical one, so more readily)
    conn.execute("MATCH (c:Character {id: $c}) SET c.visible_traits = ['Cynical']", {"c": R1["ruler"]})
    m2 = run_mission("convert_court", R1["id"], 0.0005)
    pend = (fstate().get("conversion") or {}).get("pending") or []
    check("E3 on the rare top result the RULER himself is won (piety reset, the faith ire re-priced)",
          m2.get("ruler_won") and faith_of(R1["ruler"]) == "rel_catholic"
          and R1["ruler"] in _ledger(conn), str(m2))
    check("E3b ... and the player's word names the lord",
          any(w.get("kind") == "conversion" and len(w["facts"]) == 2 for w in WORDS))
    check("E4 his realm's following is a PENDING decision, not yet made",
          len(pend) == 1 and pend[0]["ruler"] == R1["ruler"] and pend[0]["faith"] == "rel_catholic"
          and not (fstate().get("conversion") or {}).get("log")
          and all(state_faith(t_) != "rel_catholic" for t_ in held_r), str(pend))
    st = fstate()
    force({("realmfollows|", ""): 0.0})
    cm.step_pending(conn, st, pend[0]["decide_day"] - 1)
    check("E5 not before his day", len(st["conversion"]["pending"]) == 1
          and all(state_faith(t_) != "rel_catholic" for t_ in held_r))
    cm.step_pending(conn, st, pend[0]["decide_day"])
    unforce()
    fe._save_state(conn, st)
    check("E6 on his day, by rule, the realm FOLLOWS: every title he holds takes the faith "
          "(religion.set_state_faith)", all(state_faith(t_) == "rel_catholic" for t_ in held_r)
          and st["conversion"]["log"][-1]["follows"] and st["conversion"]["log"][-1]["by"] == "rule",
          str(st["conversion"]["log"][-1:]))
    check("E7 the rule: Zealous never, Cynical and Content more likely",
          cm.realm_follows_p({"zealous"}) == 0.0
          and cm.realm_follows_p({"cynical"}) > cm.realm_follows_p(set())
          and cm.realm_follows_p({"content"}) > cm.realm_follows_p(set()))
    for t_ in held_r:
        religion.set_state_faith(conn, t_, "rel_norse")
    st = fstate()
    st["conversion"] = {"pending": [{"id": "rf_x", "ruler": R1["ruler"], "faith": "rel_catholic",
                                     "old_faith": "rel_norse", "mission": "x", "won_day": 1, "decide_day": 5}],
                        "log": []}
    force({("realmfollows|", ""): 0.999})
    cm.step_pending(conn, st, 5)
    unforce()
    check("E8 ... or does not: a no leaves the realm as it was",
          all(state_faith(t_) == "rel_norse" for t_ in held_r) and st["conversion"]["log"][-1]["follows"] is False)
    religion.follow(conn, R1["ruler"], "rel_norse")
    conn.execute("MATCH (c:Character {id: $c}) SET c.visible_traits = ['Zealous']", {"c": R1["ruler"]})
    m2 = run_mission("convert_court", R1["id"], 0.0005)
    check("E9 a Zealous ruler is never won, whatever the dice", faith_of(R1["ruler"]) == "rel_norse"
          and not m2.get("ruler_won"), str(m2))
    check("E10 the daily step decides a pending record by itself (daily_step carries it)",
          (lambda s: (s.update(conversion={"pending": [{"id": "rf_y", "ruler": R1["ruler"], "faith": "rel_norse",
                                                        "old_faith": "rel_catholic", "mission": "y",
                                                        "won_day": 1, "decide_day": 9}], "log": []}),
                      step(9, s), len(s["conversion"]["pending"]) == 0 and len(s["conversion"]["log"]) == 1)[-1])(
              fstate()))

    # =========================================================================================
    print("\nF. the catch, the war, the dead")
    religion.follow(conn, R1["ruler"], "rel_norse")
    conn.execute("MATCH (c:Character {id: $c}) SET c.visible_traits = []", {"c": R1["ruler"]})
    clear_missions()
    res = om.start_mission(conn, pid, top, "convert_court", chap, R1["id"], clock[0])
    m_ = mis(res["id"])
    land(res["id"], m_["arrive_day"])
    real_war = om._at_war
    om._at_war = lambda *a, **k: True
    try:
        step(m_["due_day"])
        elig_war = (om.eligible_targets(conn, pid, "convert_court", top, clock[0]),
                    om.eligible_targets(conn, pid, "convert_county", top, clock[0]))
    finally:
        om._at_war = real_war
    m2 = mis(res["id"])
    check("F1 a host at war with the lord shuts the gates: failed, nobody converted",
          m2["state"] == "failed" and "shut" in m2["result"], str(m2))
    check("F2 a realm at war with his is not even offered", elig_war == ([], []), str(elig_war))
    nt.drop_errand(res["id"])
    tick_engine._save_journeys([x for x in tick_engine._load_journeys() if x.get("char_id") != chap])
    clock[0] = m2["home_day"] + 30
    clear_missions()
    res = om.start_mission(conn, pid, top, "convert_county", chap, T1, clock[0])
    m_ = mis(res["id"])
    land(res["id"], m_["arrive_day"])
    conn.execute("MATCH (c:Character {id: $c}) SET c.is_dead = true", {"c": chap})
    step(m_["due_day"])
    m2 = mis(res["id"])
    conn.execute("MATCH (c:Character {id: $c}) SET c.is_dead = false", {"c": chap})
    check("F3 a chaplain dead abroad ends 'failed' (the officer was gone), nothing converted",
          m2["state"] == "failed" and "gone" in m2["result"], str(m2))
    nt.drop_errand(res["id"])
    tick_engine._save_journeys([x for x in tick_engine._load_journeys() if x.get("char_id") != chap])
    clock[0] = (m2.get("home_day") or m_["due_day"]) + 30
    m2 = run_mission("convert_county", T1, 0.01, disc=0.0)
    rec = dg.load_state(conn)["p"].get(chap) or {}
    check("F4 a preacher is taken as a HERETIC (not a spy): PRISONER_OF the host's title, cause 'heretic'",
          m2.get("state") == "caught" and rec.get("cause") == "heretic" and rec.get("top") == T1
          and bool(dg.edge_of(conn, chap)), f"{m2.get('state')} {rec}")
    check("F5 held = away; the council's fixed line names a heretic preacher",
          chap in om.abroad_cids(conn) and any("heretic" in t for t in fstate().get("tidings", [])))
    clear_missions()

    # =========================================================================================
    print("\nG. the AI")
    npc = None
    gg = om._graph(conn)
    for ruler in sorted(set(gg["holder"].values())):
        if ruler == pid:
            continue
        ch = om.seat_holder(conn, ruler, "chaplain")
        if ch and ch != chap:
            npc = (ruler, ch)
            break
    check("G0 an NPC ruler with a chaplain", npc is not None)
    if npc:
        L, lch = npc
        ltop = om._top_title_of(gg, L)
        religion.follow(conn, L, "rel_catholic")
        l_own = set()
        for t_ in om._held_titles(conn, L):
            l_own.update(om._subtree(gg, t_))
        l_near = om._reach(gg, {gg["loc"][t_] for t_ in l_own if t_ in gg["loc"]}, cm.COUNTY_REACH)
        l_foreign = [t_ for t_ in sorted(gg["loc"]) if gg["holder"].get(t_) and gg["holder"][t_] != L
                     and gg["loc"][t_] in l_near and t_ not in l_own]
        for t_ in l_foreign:
            religion.set_state_faith(conn, t_, "rel_norse")
        l_vassal = [t_ for t_ in sorted(l_own) if t_ in gg["loc"] and gg["holder"].get(t_)
                    and gg["holder"][t_] != L]
        if l_vassal:
            religion.set_state_faith(conn, l_vassal[0], "rel_sunni")
            elig_v = om.eligible_targets(conn, L, "convert_county", ltop, clock[0])
            check("G0b a lord's own VASSAL's county of another faith is a county to preach in",
                  l_vassal[0] in {t_["id"] for t_ in elig_v}, str(l_vassal[:2]))
        else:
            print("NOTE: this NPC ruler has no vassal county (the player's, made in the setup, is A3)")
        d1 = clock[0] + 100
        mk1 = om._month_key(d1)
        st = fstate()
        st["missions"] = []
        st.pop("ai_missions_last", None)
        before_mm = st.get("mission_month")
        force({("aiconv|" + L, ""): 0.0, ("aiconv|", f"|{mk1}"): 0.99})
        n1 = cm.ai_missions(conn, st, d1, pid)
        unforce()
        mine = [m_ for m_ in st["missions"] if m_["owner_pid"] == L]
        check("G1 a proselytizing ruler's chaplain is sent, by the AI's OWN helper",
              l_foreign and n1 == 1 and len(mine) == 1 and mine[0]["kind"] in om.CONVERSION_KINDS
              and mine[0]["officer_cid"] == lch and mine[0]["ai"] and mine[0]["cost_month"] == 0,
              f"n1={n1} {mine} foreign={len(l_foreign)}")
        check("G2 ... leaving ai_month's cursor, AI_MONTH_CAP and ai_missions_last untouched",
              st.get("mission_month") == before_mm and "ai_missions_last" not in st
              and om.AI_MONTH_CAP == 2 and st["conversion"]["ai_month"] == mk1)
        check("G3 once a month (its own cursor)", cm.ai_missions(conn, st, d1, pid) == 0)
        d2 = d1 + 31
        mk2 = om._month_key(d2)
        st2 = fstate()
        st2["missions"] = []
        force({("aiconv|", f"|{mk2}"): 0.0})
        n2 = cm.ai_missions(conn, st2, d2, pid)
        unforce()
        check("G4 a small world-wide monthly cap of its own", 1 <= n2 <= cm.AI_CONV_CAP, str(n2))
        for i, (fid, tag) in enumerate((("rel_norse", "closed"), ("rel_atheism", "atheist"))):
            religion.follow(conn, L, fid)
            d3 = d2 + 31 * (i + 1)
            st3 = fstate()
            st3["missions"] = []
            force({("aiconv|" + L, ""): 0.0, ("aiconv|", f"|{om._month_key(d3)}"): 0.99})
            cm.ai_missions(conn, st3, d3, pid)
            unforce()
            check(f"G5 a {tag} ruler's chaplain is not sent",
                  not [m_ for m_ in st3["missions"] if m_["owner_pid"] == L])
        religion.follow(conn, L, "rel_catholic")
        check("G6 may_proselytise reads the catalogue (Catholic yes; Norse, Moon, atheism, Bogomil no)",
              cm.may_proselytise("rel_catholic") and not cm.may_proselytise("rel_norse")
              and not cm.may_proselytise("rel_matriarchal") and not cm.may_proselytise("rel_atheism")
              and not cm.may_proselytise("rel_cathar"))
        # a preacher bound for the PLAYER'S court: a real road, seen; the watch may take him
        religion.follow(conn, pid, "rel_norse")
        clear_missions()
        ptop = om._top_title_of(om._graph(conn), pid)
        d0 = clock[0] + 400
        res = om.start_mission(conn, L, ltop, "convert_court", lch, ptop, d0, ai=True)
        mm = mis(res.get("id") or "") or {}
        js = [j for j in tick_engine._load_journeys() if nt._mission_of(j) == res.get("id")]
        check("G7 an AI chaplain preaching at the PLAYER's court rides a real road to his hall (he is seen)",
              res.get("ok") and mm.get("physical") and len(js) == 1 and mm.get("target_cid") == pid
              and mm.get("faith") == "rel_catholic", str(res))
        if res.get("ok"):
            land(res["id"], mm["arrive_day"])
            check("G8 he is a guest at the player's court while he preaches",
                  bool((nt.errand_of(res["id"])["visit"] or {}).get("mission_id")))
            wp_heretic = cm.watch_p(conn, mm, pid)
            religion.follow(conn, pid, "rel_catholic")
            wp_same = cm.watch_p(conn, mm, pid)
            religion.follow(conn, pid, "rel_norse")
            check("G9 the watch's strength: set for a heretic's preacher, nil for one of the player's own faith",
                  wp_heretic == cm.WATCH_P and wp_same == 0.0, f"{wp_heretic} {wp_same}")
            st5 = fstate()
            out = {"tidings": [], "events": []}
            force({("watch|", ""): 0.0})
            om._watch(conn, st5, mm["arrive_day"] + 1, pid, out)
            unforce()
            fe._save_state(conn, st5)
            m3 = mis(res["id"])
            rec = dg.load_state(conn)["p"].get(lch) or {}
            check("G10 the player's watch takes him as a heretic: held at the player's seal, a tiding for the "
                  "player", m3["state"] == "caught" and rec.get("cause") == "heretic" and out["tidings"]
                  and "preacher" in out["tidings"][0], f"{m3.get('state')} {rec} {out['tidings']}")
            conn.execute("MATCH (c:Character {id: $c})-[r:PRISONER_OF]->(:TitleNode) DELETE r", {"c": lch})
            nt.drop_errand(res["id"])
        religion.follow(conn, pid, "rel_catholic")

    # =========================================================================================
    print("\nH. the chaplain's seat follows the faith")
    cands = []
    gg = om._graph(conn)
    for ruler in sorted(set(gg["holder"].values())):
        if ruler == pid or (npc and ruler == npc[0]):
            continue
        ch = om.seat_holder(conn, ruler, "chaplain")
        if ch and ch != chap:
            cands.append((ruler, ch))
        if len(cands) >= 2:
            break
    # review fixes: the player's court is ASKED (a visiting chaplain asks the lord himself, once); the
    # chaplain's seat reads the RULER's own faith first and a surviving chaplain takes the new faith's title
    religion.follow(conn, pid, "rel_norse")
    pcourt = mint("Male", "PCourtier", noble=True, roles=["Courtier"], fort=om._seat_fort(conn, pid), faith="rel_norse")
    mz = {"id": "probe_pc", "kind": "convert_court", "officer_cid": chap, "owner_pid": chap, "target_tid": top,
          "due_day": clock[0]}
    stz = fstate()
    outz = cm._success(conn, stz, mz, om._graph(conn), clock[0], pid, "rel_catholic", pid, 0.5, 0.1, 0.5)
    from db import conversion as _cv2
    check("H0a a visiting chaplain who wins the PLAYER's court puts the question to the lord himself, once",
          outz == "done" and len(_cv2.pair_contracts(conn, chap, pid)) == 1 and faith_of(pid) == "rel_norse"
          and int(mz.get("asked") or 0) >= 1, f"{outz} {mz}")
    check("H0b ... and his court is asked too, never flipped",
          faith_of(pcourt) == "rel_norse" or len(_cv2.pair_contracts(conn, chap, pcourt)) == 1)
    religion.follow(conn, pid, "rel_catholic")
    check("H0 two more NPC rulers with chaplains", len(cands) == 2, str(len(cands)))
    if len(cands) == 2:
        (R3, c3), (R4, c4) = cands

        def held_of(c_):
            return [r_[0] for r_ in rows(conn, "MATCH (c:Character {id: $c})-[:HOLDS_TITLE]->(t:TitleNode) "
                                               "RETURN t.id ORDER BY t.id", {"c": c_})]
        conn.execute("MATCH (c:Character {id: $c}) SET c.gender = 'Female', c.roles = ['Chaplain'], "
                     "c.council_of = $p", {"c": c3, "p": R3})
        for t_ in held_of(R3):
            religion.set_state_faith(conn, t_, "rel_matriarchal")
        religion.follow(conn, R3, "rel_catholic")
        check("H1 before the realm turns, the woman chaplain sits (the Moon's clergy are women)",
              om.seat_holder(conn, R3, "chaplain") == c3)
        got = rm.declare_realm_faith(conn, R3)
        check("H2 the realm follows its ruler into a faith of male clergy: the woman chaplain is vacated",
              got.get("ok") and got.get("titles") and om.seat_holder(conn, R3, "chaplain") == "",
              f"{got} -> {om.seat_holder(conn, R3, 'chaplain')!r}")
        conn.execute("MATCH (c:Character {id: $c}) SET c.gender = 'Male', c.roles = ['Chaplain'], "
                     "c.council_of = $p", {"c": c4, "p": R4})
        for t_ in held_of(R4):
            religion.set_state_faith(conn, t_, "rel_catholic")
        religion.follow(conn, R4, "rel_catholic")   # the seat reads the RULER's own faith first: a world-given one may allow women
        st = fstate()
        cm.month_step(conn, st, clock[0] + 900, pid)
        fe._save_state(conn, st)
        check("H3 a chaplain the seat's faith allows stays", om.seat_holder(conn, R4, "chaplain") == c4)
        conn.execute("MATCH (c:Character {id: $c}) SET c.gender = 'Female'", {"c": c4})
        st = fstate()
        cm.month_step(conn, st, clock[0] + 931, pid)
        fe._save_state(conn, st)
        check("H4 ... and the monthly sweep vacates one it bars (a change that came by any door)",
              om.seat_holder(conn, R4, "chaplain") == "")
        conn.execute("MATCH (c:Character {id: $c}) SET c.roles = ['Chaplain'], c.council_of = $p",
                     {"c": c4, "p": R4})
        for t_ in held_of(R4):
            religion.set_state_faith(conn, t_, "rel_norse")
        religion.follow(conn, R4, "rel_norse")      # the seat follows the RULER's own faith (review fix)
        check("H5 a faith without a sex restriction keeps a woman chaplain",
              cm.chaplain_check(conn, R4) == "" and om.seat_holder(conn, R4, "chaplain") == c4)
        # the seat reads the RULER's own faith first: a Moon ruler holding a tolerated Catholic county keeps
        # her priestess (the titles' faith would bar her), and a surviving chaplain takes the new faith's title
        conn.execute("MATCH (c:Character {id: $c}) SET c.gender = 'Female', c.roles = ['Chaplain'], "
                     "c.council_of = $p", {"c": c4, "p": R4})
        for t_ in held_of(R4):
            religion.set_state_faith(conn, t_, "rel_catholic")
        religion.follow(conn, R4, "rel_matriarchal")
        check("H6 a ruler's OWN faith governs his chaplain's seat, not a tolerated county's",
              ce._chaplain_faith(conn, R4)[1].lower() == "female" and cm.chaplain_check(conn, R4) == ""
              and om.seat_holder(conn, R4, "chaplain") == c4)
        old_title = (catalog.CATALOG.get("rel_norse", {}).get("clergy") or {}).get("court")
        religion.follow(conn, R4, "rel_catholic")
        conn.execute("MATCH (c:Character {id: $c}) SET c.gender = 'Male', c.roles = $r",
                     {"c": c4, "r": [old_title] if old_title else ["Chaplain"]})
        cm.chaplain_check(conn, R4)
        new_title = ce._chaplain_faith(conn, R4)[0]
        croles = [r_.lower() for r_ in (one(conn, "MATCH (c:Character {id: $c}) RETURN c.roles", {"c": c4}) or [[]])[0]]
        check("H7 a chaplain who keeps his seat when the faith changes takes the new faith's title (no duplicate seat)",
              om.seat_holder(conn, R4, "chaplain") == c4 and new_title.lower() in croles
              and (not old_title or old_title.lower() == new_title.lower() or old_title.lower() not in croles),
              f"{croles} {new_title}")
    word_mod.send_word = real_send
    unforce()


def _turn(conn, fn, catholics):
    """The souls that newly follow Catholicism across one call."""
    before = catholics()
    fn()
    return catholics() - before


def _ledger(conn):
    import json
    row = one(conn, "MATCH (g:GameState) RETURN g.religion_state")
    try:
        return (json.loads(row[0]) if row and row[0] else {}).get("faith_priced") or {}
    except Exception:
        return {}


if __name__ == "__main__":
    sys.exit(main())
