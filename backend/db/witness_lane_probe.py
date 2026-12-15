"""
witness_lane_probe.py - PRESSING AND GRIEVANCE (Crimes & Punishment C3), the
witness lane and the case spine, through the REAL entry points on REAL souls
of the world copy.

Pins:
  A. REACHABLE  - deeds.witness_choice yields press, tell, confront, leverage
                  and silent (keyed on the deed id: a different minute, a
                  different die), and the lane EXECUTES each:
                    press     the deed's case goes 'accused' (minted if none)
                              and the witness stands as accuser
                    tell      the betrayed spouse learns it 'told' and her
                              regard of the doers falls; the lord is told by
                              the word door (a deed_report) for a crime in his
                              county
                    confront  a tone='confront' background scene opens with the
                              witness as mover and the doer as the other, and
                              is NOT dressed as a date
                    leverage  the witness keeps a memory of it
                    silent    nothing at all
  B. BURST-IN   - a doer in a background talk is drawn out of it; a doer in the
                  PLAYER's parley is left alone; no shared room, no scene
  C. REGARD     - the heart moves ONCE per knower per deed
  D. THE PLAYER - never queued as a witness, never a doer of the lane, never
                  asked
  E. THE SPINE  - a pressed case reaches moot_docket, an unpressed grievance
                  does not and LAPSES after GRIEVANCE_LAPSE_DAYS (and a later
                  press revives it); a hue raised in the act is pressing; a
                  murder found is; a pressed NOBLE's case is bound to the shire
  F. KUZU 10    - no NULL string on the rows this adds

Runs on a COPY of the world (never the live file), through the runner:
    backend/.venv/Scripts/python.exe backend/db/run_probes.py --probe witness_lane_probe
"""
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
from db import deeds  # noqa: E402
from db import deed_witness as dw  # noqa: E402
from db import justice_engine as je  # noqa: E402
from db import justice_model as jm  # noqa: E402
from db import idle_engine as ie  # noqa: E402
from db import npc_scene  # noqa: E402
from db import crime_actions as ca  # noqa: E402
from db import word  # noqa: E402

PASSED, FAILED = [], []


def check(name, cond, detail=""):
    (PASSED if cond else FAILED).append(name)
    print(("PASS " if cond else "FAIL ") + name
          + (f" - {detail}" if detail and not cond else ""))


def finish():
    print(f"\n{len(PASSED)} passed, {len(FAILED)} failed")
    for f in FAILED:
        print(f"  FAILED: {f}")
    sys.exit(1 if FAILED else 0)


def rows(conn, q, p=None):
    res = conn.execute(q, p or {})
    out = []
    while res.has_next():
        out.append(res.get_next())
    return out


def one(conn, q, p=None):
    r = rows(conn, q, p)
    return r[0] if r else None


# ---------------------------------------------------------------------------
# The cast: real souls, moved into the player's room
# ---------------------------------------------------------------------------

def player_room(conn):
    r = one(conn, "MATCH (p:Character)-[:LOCATED_IN]->(l:LocationNode) "
                  "WHERE 'Player' IN p.roles RETURN p.id, l.id "
                  "ORDER BY p.id")
    return (r[0], r[1]) if r else (None, None)


def relocate(conn, cids, room):
    for cid in cids:
        conn.execute("MATCH (c:Character {id: $c})-[r:LOCATED_IN]->"
                     "(:LocationNode) DELETE r", {"c": cid})
        conn.execute("MATCH (c:Character {id: $c})-[r:SLEEPS_AT]->"
                     "(:LocationNode) DELETE r", {"c": cid})
        conn.execute("MATCH (c:Character {id: $c}), (l:LocationNode "
                     "{id: $l}) CREATE (c)-[:LOCATED_IN]->(l)",
                     {"c": cid, "l": room})


def set_traits(conn, cid, visible=(), hidden=()):
    conn.execute("MATCH (c:Character {id: $c}) SET c.visible_traits = $v, "
                 "c.hidden_traits = $h", {"c": cid, "v": list(visible),
                                          "h": list(hidden)})


def adult_pool(conn, enriched=True, noble=None, exclude=()):
    out = []
    for cid, ph, nob in rows(
            conn, "MATCH (c:Character) WHERE NOT coalesce(c.is_dead, false) "
                  "AND NOT 'Player' IN c.roles AND c.dob IS NOT NULL "
                  "RETURN c.id, coalesce(c.is_placeholder, false), "
                  "coalesce(c.is_noble, false) ORDER BY c.id"):
        if cid in exclude or (enriched and ph) or (not enriched and not ph):
            continue
        if noble is not None and bool(nob) != noble:
            continue
        age = deeds.age_now(conn, cid)
        if age is None or not (20 <= age <= 60):
            continue
        out.append(cid)
    return out


def unmarry(conn, cid):
    # Kuzu refuses an undirected DELETE: two directed ones
    conn.execute("MATCH (a:Character {id: $c})-[r:MARRIED_TO]->"
                 "(b:Character) DELETE r", {"c": cid})
    conn.execute("MATCH (a:Character)-[r:MARRIED_TO]->"
                 "(b:Character {id: $c}) DELETE r", {"c": cid})


def marry(conn, a, b):
    unmarry(conn, a)
    unmarry(conn, b)
    conn.execute("MATCH (x:Character {id: $a}), (y:Character {id: $b}) "
                 "CREATE (x)-[:MARRIED_TO]->(y)", {"a": a, "b": b})
    conn.execute("MATCH (x:Character {id: $a}), (y:Character {id: $b}) "
                 "CREATE (y)-[:MARRIED_TO]->(x)", {"a": a, "b": b})


def clear_regard(conn, a, b):
    for t in ("OPINION_OF", "TRUST_OF", "FEAR_OF"):
        conn.execute(f"MATCH (x:Character {{id: $a}})-[r:{t}]->"
                     f"(y:Character {{id: $b}}) DELETE r", {"a": a, "b": b})


def score(conn, a, b, table="OPINION_OF"):
    r = one(conn, f"MATCH (x:Character {{id: $a}})-[r:{table}]->"
                  f"(y:Character {{id: $b}}) RETURN r.score",
            {"a": a, "b": b})
    return int(r[0] or 0) if r else 0


def clock_min(conn):
    from db import drama_engine as de
    return int(de.now_abs(conn))


# ---------------------------------------------------------------------------
# helpers around the lane
# ---------------------------------------------------------------------------

def roster_of(conn, cids):
    out = []
    for c in cids:
        r = one(conn, "MATCH (x:Character {id: $c}) RETURN x.name", {"c": c})
        out.append({"cid": c, "name": (r[0] if r else c), "age": 30,
                    "is_placeholder": False, "role_key": None,
                    "traits": set()})
    return out


def run_lane(conn, fort, room, pid, cids, t, locs=None):
    locs = dict(locs) if locs else {c: room for c in cids}
    locs.setdefault(pid, room)
    return ie._deed_witness_lane(conn, fort, locs, roster_of(conn, cids),
                                 pid, [], t)


def find_deed(conn, kind, actor, witness, want, t0, victim="", place="",
              fort="", partner=None, tries=400, facts=None):
    """Record deeds that differ only by minute until the witness's keyed die
    says `want`; returns (deed_id, minute) or (None, None). Recorded WITHOUT
    witnesses, so nothing is queued yet."""
    for i in range(tries):
        t = t0 + i
        did = deeds.record(
            conn, kind, actor, partner_ids=[partner] if partner else (),
            victim_id=victim, place_id=place, fort_id=fort, minute=t,
            facts=facts or (), origin="probe")
        deed = deeds.get(conn, did)
        if deeds.witness_choice(conn, witness, deed) == want:
            return did, t
    return None, None


def main():
    db_dir = world_paths.db_file()
    db = kuzu.Database(db_dir)
    conn = kuzu.Connection(db)
    try:
        run(conn)
    finally:
        del conn
        db.close()
    finish()


def run(conn):
    je.configure(conn)
    deeds.configure(conn)
    pid, room = player_room(conn)
    check("the player stands in a room", bool(pid and room), f"{pid} {room}")
    if not (pid and room):
        return
    fort = deeds._fort_of_place(conn, room)
    county = je.county_of(conn, fort)
    check("his room is under a fort in a county",
          bool(fort and county), f"{fort} {county}")
    check("the player's seat county is that county",
          dw.player_county(conn) == county,
          f"{dw.player_county(conn)} vs {county}")
    base = clock_min(conn) + 1000

    # --- the cast -----------------------------------------------------------
    enr = adult_pool(conn, enriched=True, noble=False)
    pls = adult_pool(conn, enriched=False, noble=False)
    nobles = adult_pool(conn, enriched=True, noble=True)
    check("the world has enough enriched commoners to stage a cast",
          len(enr) >= 8, str(len(enr)))
    if len(enr) < 8:
        return
    thief, witness, victim, partner, spouse, bystander, d2, w2 = enr[:8]
    relocate(conn, [thief, witness, victim, partner, bystander, d2, w2], room)
    spouse_room = room          # the betrayed is NOT in the room, below
    set_traits(conn, witness)
    set_traits(conn, thief)
    set_traits(conn, victim)
    set_traits(conn, partner)
    set_traits(conn, bystander)
    set_traits(conn, d2)
    set_traits(conn, w2)
    for c in (thief, witness, victim, partner, spouse, bystander, d2, w2):
        unmarry(conn, c)
    marry(conn, thief, spouse)
    other_room = one(conn, "MATCH (f:LocationNode)-[:CONTAINS]->"
                           "(s:LocationNode)-[:CONTAINS]->(r:LocationNode) "
                           "WHERE r.type = 'Room' AND r.id <> $r "
                           "AND f.id <> $f RETURN r.id ORDER BY r.id",
                     {"r": room, "f": fort})
    relocate(conn, [spouse], other_room[0] if other_room else room)

    # --- A. the queue gate --------------------------------------------------
    print("\nA. the gate - who is queued to witness")
    did0 = deeds.record(conn, "theft", thief, victim_id=victim, place_id=room,
                        fort_id=fort, minute=base - 50, origin="probe")
    ie._notes.pop(witness, None)
    check("an NPC seeing an NPC theft in the player's bubble is QUEUED",
          deeds.learn(conn, witness, did0, "saw", base - 50) is True
          and bool((ie._notes.get(witness) or {}).get("deed_witness")),
          str(ie._notes.get(witness)))
    ie._notes.pop(witness, None)
    ie._notes.pop(thief, None)
    check("the doers themselves are never queued",
          not ie.queue_deed_witness(conn, thief, did0, base)
          and not (ie._notes.get(thief) or {}).get("deed_witness"))
    far = [c for c in (pls or enr)[8:] if c not in (thief, witness, victim)][:1]
    if far:
        other = one(conn, "MATCH (f:LocationNode)-[:CONTAINS]->"
                          "(s:LocationNode)-[:CONTAINS]->(r:LocationNode) "
                          "WHERE r.type = 'Room' AND f.id <> $f "
                          "RETURN r.id ORDER BY r.id", {"f": fort})
        if other:
            relocate(conn, far, other[0])
            ie._notes.pop(far[0], None)
            deeds.learn(conn, far[0], did0, "saw", base - 49)
            check("a witness OUTSIDE the player's bubble is not queued",
                  not (ie._notes.get(far[0]) or {}).get("deed_witness"))

    # --- D. the player is never asked ---------------------------------------
    print("\nD. the player is never asked")
    ie._notes.pop(pid, None)
    check("the player seeing an NPC deed is not queued",
          not ie.queue_deed_witness(conn, pid, did0, base)
          and not (ie._notes.get(pid) or {}).get("deed_witness"))
    pdeed = deeds.record(conn, "theft", pid, victim_id=victim, place_id=room,
                         fort_id=fort, minute=base - 40, origin="probe")
    ie._notes.pop(bystander, None)
    deeds.learn(conn, bystander, pdeed, "saw", base - 40)
    check("a deed the PLAYER did is not the lane's (his catches have their "
          "own path)", not (ie._notes.get(bystander) or {}).get(
              "deed_witness"))
    res = dw.resolve(conn, bystander, pdeed, base)
    check("resolve() never presses a player's deed (silent)",
          res.get("choice") == "silent"
          and one(conn, "MATCH (k:CaseNode) WHERE k.deed_id = $d RETURN k.id",
                  {"d": pdeed}) is None, str(res))
    res = dw.resolve(conn, pid, did0, base)
    check("resolve() never asks the player what he does (silent)",
          res.get("choice") == "silent", str(res))
    ie._notes.pop(bystander, None)

    # --- A. the five choices, through the lane ------------------------------
    print("\nA. the five choices - reachable, and executed by the lane")
    # the witness is the VICTIM of the theft: the heaviest stake (1.0)
    # press ---------------------------------------------------------------
    did_p, t_p = find_deed(conn, "theft", thief, victim, "press", base,
                           victim=victim, place=room, fort=fort)
    check("press is reachable (a victim's keyed die lands on it)",
          bool(did_p))
    if did_p:
        ie._notes.pop(victim, None)
        deeds.learn(conn, victim, did_p, "saw", t_p)
        check("  the witness is queued", bool(
            (ie._notes.get(victim) or {}).get("deed_witness")))
        acted = run_lane(conn, fort, room, pid, [victim, thief, witness], t_p)
        k = one(conn, "MATCH (k:CaseNode) WHERE k.deed_id = $d "
                      "RETURN k.id, k.state, k.accuser_id, k.crime, k.court",
                {"d": did_p})
        check("  the lane took the turn and PRESSED: the case is 'accused', "
              "the victim its accuser",
              acted and bool(k) and k[1] == "accused" and k[2] == victim
              and k[3] == "theft", f"{acted} {k}")
        check("  KNOWS_DEED.pressed is set",
              any(c == victim and p for c, _v, p in deeds.knowers(
                  conn, did_p)), str(deeds.knowers(conn, did_p)))
        check("  the note is consumed",
              not (ie._notes.get(victim) or {}).get("deed_witness"))
        if k:
            kc = je.case_of(conn, k[0])
            dock = [c["id"] for c in je.moot_docket(conn, kc["county_id"])]
            check("  a PRESSED case reaches the moot docket (its county)",
                  kc["court"] != "hall" or k[0] in dock,
                  f"{kc['court']} {dock}")

    # tell ----------------------------------------------------------------
    # an affair: the thief (married to `spouse`) and `partner`; the witness
    # is a bystander (the weakest stake) - tell is still reachable
    facts_aff = deeds.intimacy_facts(conn, thief, partner)
    check("the staged affair reads as married_other",
          "married_other" in facts_aff, str(facts_aff))
    did_t, t_t = find_deed(conn, "intimacy", thief, witness, "tell",
                           base + 1000, partner=partner, place=room,
                           fort=fort, facts=facts_aff)
    check("tell is reachable", bool(did_t))
    if did_t:
        clear_regard(conn, spouse, thief)
        ie._notes.pop(witness, None)
        deeds.learn(conn, witness, did_t, "saw", t_t)
        acted = run_lane(conn, fort, room, pid, [witness, thief, partner],
                         t_t)
        told = [c for c, via, _p in deeds.knowers(conn, did_t)
                if via == "told"]
        check("  the lane took the turn and TOLD: the betrayed spouse "
              "learned it", acted and spouse in told, f"{acted} {told}")
        check("  ...and her regard of the doer fell (the betrayed: 1.0 "
              "stake)", score(conn, spouse, thief) < 0,
              str(score(conn, spouse, thief)))
    # tell of a CRIME in the lord's county: the word door (a deed_report)
    did_t2, t_t2 = find_deed(conn, "theft", thief, bystander, "tell",
                             base + 2000, victim=victim, place=room,
                             fort=fort)
    if did_t2:
        before = rows(conn, "MATCH (e:EventNode) WHERE e.template_key = "
                            "'word_deed_report' RETURN e.id ORDER BY e.id")
        ie._notes.pop(bystander, None)
        deeds.learn(conn, bystander, did_t2, "saw", t_t2)
        run_lane(conn, fort, room, pid, [bystander, thief, victim], t_t2)
        after = rows(conn, "MATCH (e:EventNode) WHERE e.template_key = "
                           "'word_deed_report' RETURN e.id ORDER BY e.id")
        check("  a theft told in the player's county reaches the LORD by "
              "the word door (a deed_report event)",
              len(after) == len(before) + 1, f"{len(before)} -> {len(after)}")
        check("  ...and the victim, who had not seen it, was told too",
              any(c == victim and via == "told" for c, via, _p in
                  deeds.knowers(conn, did_t2)),
              str(deeds.knowers(conn, did_t2)))
    else:
        check("tell of a crime is reachable", False)

    # leverage ------------------------------------------------------------
    set_traits(conn, w2, visible=["Greedy", "Deceitful"])
    did_l, t_l = find_deed(conn, "theft", thief, w2, "leverage", base + 3000,
                           victim=victim, place=room, fort=fort)
    check("leverage is reachable (for a Greedy, Deceitful witness)",
          bool(did_l))
    if did_l:
        ie._notes.pop(w2, None)
        mems_before = len(rows(conn, "MATCH (c:Character {id: $c})-"
                                     "[:HAS_MEMORY]->(m:MemoryNode) "
                                     "RETURN m.id", {"c": w2}))
        deeds.learn(conn, w2, did_l, "saw", t_l)
        acted = run_lane(conn, fort, room, pid, [w2, thief, victim], t_l)
        mems = rows(conn, "MATCH (c:Character {id: $c})-[:HAS_MEMORY]->"
                          "(m:MemoryNode) RETURN m.subjective_summary",
                    {"c": w2})
        check("  the lane took the turn: the witness keeps a memory of "
              "holding it", acted and len(mems) == mems_before + 1
              and any("keep it to myself" in (m[0] or "") for m in mems),
              f"{acted} {mems[-1:]}")
        check("  ...and nothing else: no case, nothing told",
              one(conn, "MATCH (k:CaseNode) WHERE k.deed_id = $d RETURN k.id",
                  {"d": did_l}) is None
              and not [1 for c, via, _p in deeds.knowers(conn, did_l)
                       if via == "told"])

    # silent --------------------------------------------------------------
    did_s, t_s = find_deed(conn, "theft", thief, bystander, "silent",
                           base + 4000, victim=victim, place=room, fort=fort)
    check("silent is reachable", bool(did_s))
    if did_s:
        ie._notes.pop(bystander, None)
        n_mem = len(rows(conn, "MATCH (c:Character {id: $c})-[:HAS_MEMORY]->"
                               "(m:MemoryNode) RETURN m.id",
                         {"c": bystander}))
        deeds.learn(conn, bystander, did_s, "saw", t_s)
        acted = run_lane(conn, fort, room, pid, [bystander, thief, victim],
                         t_s)
        check("  the lane took the turn and did NOTHING (no case, no one "
              "told, no memory)",
              acted and one(conn, "MATCH (k:CaseNode) WHERE k.deed_id = $d "
                                  "RETURN k.id", {"d": did_s}) is None
              and not [1 for c, via, _p in deeds.knowers(conn, did_s)
                       if via == "told"]
              and len(rows(conn, "MATCH (c:Character {id: $c})-[:HAS_MEMORY]"
                                 "->(m:MemoryNode) RETURN m.id",
                           {"c": bystander})) == n_mem)

    # confront ------------------------------------------------------------
    print("\nB. confront - the burst-in")
    set_traits(conn, d2)
    # witness and doer must be SOULS WITH SHEETS to speak (enriched), and in
    # one room
    did_c, t_c = find_deed(conn, "theft", d2, victim, "confront",
                           base + 5000, victim=victim, place=room, fort=fort)
    check("confront is reachable", bool(did_c))
    if did_c:
        # the date dressing is suppressed (unit): a courting pair would be
        # dressed as a date by a plain open_scene, and is not by no_date
        from db import romance_engine
        real_open = romance_engine.date_open
        romance_engine.date_open = lambda *a, **k: {
            "n": 1, "directives": {}, "partner": "x"}
        try:
            check("(unit) a plain scene between a courting pair IS dressed "
                  "as a date",
                  npc_scene.open_scene(conn, fort, {"cid": victim,
                                                    "name": "V"},
                                       {"cid": d2, "name": "D"}, room,
                                       base, tone="confront",
                                       locations={victim: room, d2: room})
                  and npc_scene.live().get("date") is not None)
            npc_scene.close("probe")
            check("(unit) ...and a confrontation (no_date) is not",
                  npc_scene.open_scene(conn, fort, {"cid": victim,
                                                    "name": "V"},
                                       {"cid": d2, "name": "D"}, room,
                                       base, tone="confront",
                                       locations={victim: room, d2: room},
                                       no_date=True)
                  and npc_scene.live().get("date") is None
                  and npc_scene.live().get("tone") == "confront")
            npc_scene.close("probe")
        finally:
            romance_engine.date_open = real_open
        ie._notes.pop(victim, None)
        deeds.learn(conn, victim, did_c, "saw", t_c)
        acted = run_lane(conn, fort, room, pid, [victim, d2], t_c)
        sc = npc_scene.live()
        check("  the lane took the turn and BURST IN: a confront scene "
              "with the witness as mover and the doer as the other",
              acted and sc is not None and sc["tone"] == "confront"
              and sc["a"]["cid"] == victim and sc["b"]["cid"] == d2
              and sc.get("date") is None,
              f"{acted} {sc and (sc['tone'], sc['a']['cid'], sc['b']['cid'])}")
        check("  the wrong at issue rides the scene (fixed narration)",
              bool(sc) and "wrong" not in (sc.get("reason") or "").lower()
              and bool((sc.get("reason") or "").strip()),
              str(sc and sc.get("reason")))
        if npc_scene.live():
            npc_scene.close("probe")

        # a doer in a background talk is drawn out of it
        ie._notes.pop(victim, None)
        # (his learning the deed moves his regard of the doer, and since the
        # CASES epic that can tip the keyed die off 'confront': learn first,
        # quietly, and keep the first deed whose die still says confront)
        did_c2 = t_c2 = None
        for _i in range(40):
            _d, _t = find_deed(conn, "theft", d2, victim, "confront",
                               base + 6000 + 500 * _i, victim=victim,
                               place=room, fort=fort)
            if not _d:
                break
            deeds.learn(conn, victim, _d, "saw", _t, queue=False)
            if deeds.witness_choice(conn, victim, deeds.get(conn, _d))                     == "confront":
                did_c2, t_c2 = _d, _t
                break
        if did_c2:
            opened = npc_scene.open_scene(
                conn, fort, {"cid": d2, "name": "D"},
                {"cid": bystander, "name": "B"}, room, t_c2, tone="talk",
                locations={d2: room, bystander: room, victim: room})
            ie.queue_deed_witness(conn, victim, did_c2, t_c2)
            acted = run_lane(conn, fort, room, pid, [victim, d2, bystander],
                             t_c2)
            sc = npc_scene.live()
            check("  a doer in a background talk is drawn OUT of it and the "
                  "witness has it out with them (the old talk ends)",
                  bool(opened) and acted and sc is not None
                  and sc["tone"] == "confront"
                  and {m["cid"] for m in npc_scene.members(sc)}
                  == {victim, d2}, f"{opened} {acted} "
                  f"{sc and npc_scene.member_cids(sc)}")
            if npc_scene.live():
                npc_scene.close("probe")

        # a doer in the PLAYER's parley is left alone here
        did_c3, t_c3 = find_deed(conn, "theft", d2, victim, "confront",
                                 base + 7000, victim=victim, place=room,
                                 fort=fort)
        if did_c3:
            real_live = ie._main_live

            class _M:
                active_parley_members = {d2, pid}
            ie._main_live = lambda: _M()
            try:
                ie._notes.pop(victim, None)
                deeds.learn(conn, victim, did_c3, "saw", t_c3)
                run_lane(conn, fort, room, pid, [victim, d2], t_c3)
            finally:
                ie._main_live = real_live
            check("  a doer in the PLAYER's parley is left alone (the "
                  "lane opens no scene; that path is the hearing's)",
                  npc_scene.live() is None)
        # no shared room: nothing
        did_c4, t_c4 = find_deed(conn, "theft", d2, victim, "confront",
                                 base + 8000, victim=victim, place=room,
                                 fort=fort)
        if did_c4:
            ie._notes.pop(victim, None)
            deeds.learn(conn, victim, did_c4, "saw", t_c4)
            run_lane(conn, fort, room, pid, [victim, d2], t_c4,
                     locs={victim: room, d2: "somewhere_else", pid: room})
            check("  with no shared room, nothing happens",
                  npc_scene.live() is None)

    # --- C. regard moves once per knower ------------------------------------
    print("\nC. the heart moves once per knower per deed")
    r_a, r_b = enr[8] if len(enr) > 8 else bystander, thief
    clear_regard(conn, r_a, r_b)
    did_r = deeds.record(conn, "theft", r_b, victim_id=victim, place_id=room,
                         fort_id=fort, minute=base + 9000, origin="probe")
    s0 = score(conn, r_a, r_b)
    deeds.learn(conn, r_a, did_r, "saw", base + 9000, queue=False)
    s1 = score(conn, r_a, r_b)
    deeds.learn(conn, r_a, did_r, "told", base + 9001, queue=False)
    deeds.learn(conn, r_a, did_r, "saw", base + 9002, queue=False)
    s2 = score(conn, r_a, r_b)
    check("learning a shameful deed lowers the knower's regard of the doer",
          s1 < s0, f"{s0} -> {s1}")
    check("  learning it AGAIN (told, saw) moves nothing more",
          s2 == s1, f"{s1} -> {s2}")

    # --- E. the case spine --------------------------------------------------
    print("\nE. the spine - grievance, pressed, lapsed")
    cs = enr[8:] if len(enr) > 8 else []
    accuser = witness
    t0 = 1440 * 41000
    g_acc = thief
    # CASES C1 (4f.2): a doer already standing charged with this crime in the
    # county is not charged twice - a second press folds into that case. The
    # earlier sections left such a case against the thief: close them, so
    # this section's pressed case is its own.
    for (_old,) in je._rows(conn, "MATCH (k:CaseNode) WHERE k.accused_id = $a "
                            "AND k.state IN $st RETURN k.id ORDER BY k.id",
                            {"a": g_acc, "st": list(je.CHARGED_STATES)}):
        je._set_case(conn, _old, state="settled")
    cid_g = je.mint_from_caught(conn, "evw_c3_grievance", g_acc, accuser,
                                fort, t0, identified=True)
    cid_p = je.mint_from_caught(conn, "evw_c3_pressed", g_acc, accuser, fort,
                                t0 + 5, identified=True)
    case_g = je.case_of(conn, cid_g)
    check("a catch mints a 'grievance' (the wrong is on record, nobody "
          "pressed it)", case_g["state"] == "grievance", case_g["state"])
    dock = [c["id"] for c in je.moot_docket(conn, case_g["county_id"])]
    check("an unpressed grievance is NOT on the moot docket",
          cid_g not in dock and "grievance" not in je.DOCKET_STATES,
          str(dock))
    pdeed_id = je._deed_id_of(conn, je.case_of(conn, cid_p))
    pressed = deeds.press(conn, accuser, pdeed_id, t0 + 6)
    check("pressing moves that case to 'accused'",
          pressed == cid_p and je.case_of(conn, cid_p)["state"] == "accused",
          str(pressed))
    dock = [c["id"] for c in je.moot_docket(conn, case_g["county_id"])]
    if je.case_of(conn, cid_p)["court"] == "hall":
        check("a PRESSED case reaches the moot docket; the grievance beside "
              "it does not", cid_p in dock and cid_g not in dock, str(dock))
    d0 = t0 // 1440
    je._lapse_grievances(conn, d0 + jm.GRIEVANCE_LAPSE_DAYS)
    check(f"a grievance is still a grievance at {jm.GRIEVANCE_LAPSE_DAYS} "
          "days", je.case_of(conn, cid_g)["state"] == "grievance")
    n = je._lapse_grievances(conn, d0 + jm.GRIEVANCE_LAPSE_DAYS + 1)
    check("...and LAPSES the day after (its deed stays)",
          je.case_of(conn, cid_g)["state"] == "lapsed" and n >= 1
          and deeds.get(conn, je._deed_id_of(conn, je.case_of(conn, cid_g)))
          is not None, str(n))
    check("a pressed case is never lapsed",
          je.case_of(conn, cid_p)["state"] == "accused")
    check("'lapsed' is a case state and 'grievance' is not a docket state",
          "lapsed" in jm.CASE_STATES and jm.GRIEVANCE_LAPSE_DAYS == 14
          and je.DOCKET_STATES == ("accused",))
    gdeed = je._deed_id_of(conn, je.case_of(conn, cid_g))
    # C1 (4f.2): pressed while the other charge still stands, it would fold
    # into that one; the pressed case is closed first so this one is its own.
    je._set_case(conn, cid_p, state="settled")
    revived = deeds.press(conn, accuser, gdeed, t0 + 1440 * 20)
    check("a lapsed grievance can still be pressed later",
          revived == cid_g and je.case_of(conn, cid_g)["state"] == "accused")
    check("lapsing is idempotent (nothing left to lapse)",
          je._lapse_grievances(conn, d0 + jm.GRIEVANCE_LAPSE_DAYS + 1) == 0)

    # a hue raised in the act is pressing by nature
    hue_case = je.mint_from_caught(conn, "evw_c3_hue", g_acc, accuser, fort,
                                   t0 + 100, identified=True)
    ca.raise_hue(conn, g_acc, fort, "evw_c3_hue", accuser, t0 + 101)
    kh = je.case_of(conn, hue_case)
    check("a hue raised in the act moves the case to 'accused', the raiser "
          "its accuser", kh["state"] == "accused"
          and kh["accuser_id"] == accuser, str(kh["state"]))
    ca.clear_hue(g_acc)
    # a hue raised by NOBODY'S case (no event) breaks nothing
    ca.raise_hue(conn, g_acc, fort, "", "", t0 + 102)
    ca.clear_hue(g_acc)
    # a murder found
    mk = je.mint_murder_case(conn, "slain_c3", thief, victim, fort, t0 + 200,
                             accuser=witness)
    check("a murder found is pressing by nature ('accused' / 'bound_over')",
          je.case_of(conn, mk)["state"] in ("accused", "bound_over"))
    # a drama exposure on the lord's own soke
    from db import drama_engine as de_
    th_x = {"id": "th_c3_expose", "template_key": "embezzlement",
            "subject_id": g_acc, "target_id": victim}
    if je.player_holds_soke(conn, fort):
        expo = de_._soke_defers(conn, fort, th_x, t0 + 250, {})
        kx = je.case_of(conn, "case_th_c3_expose")
        check("an exposure on the lord's soke is pressing by nature "
              "('accused' / 'bound_over', never a grievance)",
              expo is True and kx is not None
              and kx["state"] in ("accused", "bound_over"),
              str(kx and kx["state"]))
    # a seizure
    seiz = je.mint_from_caught(conn, "evw_c3_seize", d2, accuser, fort,
                               t0 + 300, identified=True)
    ca.seize(conn, d2, fort, "evw_c3_seize", t0 + 301, [])
    check("a seizure promotes the case ('accused' / 'bound_over')",
          je.case_of(conn, seiz)["state"] in ("accused", "bound_over"),
          je.case_of(conn, seiz)["state"])
    # a pressed NOBLE: bound to the shire (never stuck in 'accused')
    if nobles:
        nb = nobles[0]
        nd = deeds.record(conn, "theft", nb, victim_id=victim, place_id=room,
                          fort_id=fort, minute=t0 + 400, origin="probe")
        nc = deeds.press(conn, accuser, nd, t0 + 401)
        kc = je.case_of(conn, nc) if nc else None
        check("a pressed NOBLE's case is bound over to the shire",
              bool(kc) and kc["court"] == "shire"
              and kc["state"] == "bound_over", str(kc and (kc["court"],
                                                          kc["state"])))

    # the church's wrongs are the CHURCH court's (C4: court_for sends them
    # there; nothing sits for it until C6, so the case waits in 'accused'):
    # a witness's press now presses
    church = deeds.record(conn, "intimacy", thief, partner_ids=[partner],
                          place_id=room, fort_id=fort, minute=t0 + 500,
                          facts=["married_other"], origin="probe",
                          crime_key="adultery")
    conn.execute("MATCH (d:Deed {id: $d}) SET d.forum = 'church'",
                 {"d": church})
    r = dw.resolve(conn, bystander, church, t0 + 501, choice="press")
    kch = je.case_of(conn, r.get("case_id")) if r.get("case_id") else None
    check("a church-forum wrong is PRESSED to the church court (state "
          "'accused', court 'church'); nothing sits for it yet",
          r.get("choice") == "press" and bool(kch)
          and kch["court"] == "church" and kch["state"] == "accused",
          str(r))
    # a forum that is neither the secular courts' nor the church's (the
    # county faith keeps none) cannot be pressed: the witness tells instead
    nofm = deeds.record(conn, "intimacy", thief, partner_ids=[partner],
                        place_id=room, fort_id=fort, minute=t0 + 510,
                        facts=["married_other"], origin="probe",
                        crime_key="adultery")
    conn.execute("MATCH (d:Deed {id: $d}) SET d.forum = 'none'",
                 {"d": nofm})
    r = dw.resolve(conn, bystander, nofm, t0 + 511, choice="press")
    check("a wrong whose forum is neither secular nor church is carried, "
          "not pressed", r.get("choice") == "tell"
          and one(conn, "MATCH (k:CaseNode) WHERE k.deed_id = $d RETURN k.id",
                  {"d": nofm}) is None, str(r))

    # --- the wiring ---------------------------------------------------------
    print("\nThe wiring")
    import inspect
    src = inspect.getsource(ie)
    check("the idle engine keeps the SKULKER lane's player guard verbatim",
          "if not rec.get(\"is_player\"):" in src
          and "A PLAYER skulker is already fully handled by" in src)
    here = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
    te = open(os.path.join(here, "tick_engine.py"), encoding="utf-8").read()
    check("tick_engine runs the overnight roll BEFORE the doom book",
          0 < te.find("off_screen_engine.daily_pass")
          < te.find("justice_engine.daily_pass(_conn"))

    # --- F. Kuzu 10 ---------------------------------------------------------
    print("\nF. no NULL string on what this adds")
    bad = 0
    for tbl, cols in (("Deed", ("kind", "place_id", "fort_id", "county_id",
                                "crime_key", "forum", "victim_id", "facts",
                                "ref_id", "punishment", "absolved_by",
                                "origin", "text", "since_text")),
                      ("CaseNode", ("state", "crime", "accused_id",
                                    "accuser_id", "victim_id", "fort_id",
                                    "county_id", "court", "event_id",
                                    "detail", "deed_id"))):
        for c in cols:
            n = one(conn, f"MATCH (x:{tbl}) WHERE x.{c} IS NULL "
                          f"RETURN count(x)")
            if n and int(n[0]):
                bad += 1
                print(f"   NULL {tbl}.{c}: {n[0]}")
    check("no Deed / CaseNode string column is NULL", bad == 0)


if __name__ == "__main__":
    main()
