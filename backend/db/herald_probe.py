"""
herald_probe.py - THE HERALD (deed-reactions P5). Offline, on a COPY of the world:
    backend/.venv/Scripts/python.exe backend/db/run_probes.py --probe herald_probe

  A  the office: a herald is seated at a court, billed a wage only while seated;
     a lord can appoint one of his household; one herald to a lord
  B  proclaim at the lord's own hall: every soul in every room of the place
     learns the deed (via moot), nobody outside it; the lord too, being there;
     the model is asked ONCE and the line is shown as the herald's speech
  C  a model that fails: the souls still learn, NO line is shown
  D  refusals: a dead herald, a deed the lord does not know, a herald already out
  E  a far place: the herald rides (travel delays arrival), nobody knows before
     he arrives; the lord is absent so the model is not asked
  F  a pending cry survives a reload (db closed and reopened), then arrives
  G  an NPC ruler's herald cries his war at his own seat, once a day
"""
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
STATE = {}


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


class _Msg:
    def __init__(self, text):
        self.content = text


class _Choice:
    def __init__(self, text):
        self.message = _Msg(text)


class _Resp:
    def __init__(self, text):
        self.choices = [_Choice(text)]


class StubClient:
    """A completions client: answers with `reply`, or raises when it is None."""

    def __init__(self, reply):
        self.reply = reply
        self.calls = []
        outer = self

        class _C:
            def create(self, **kw):
                outer.calls.append(kw)
                if outer.reply is None:
                    raise RuntimeError("model down")
                return _Resp(outer.reply)

        class _Chat:
            completions = _C()

        self.chat = _Chat()


def knows(conn, cid, did):
    return bool(rows(conn, "MATCH (c:Character {id: $c})-[:KNOWS_DEED]->"
                           "(d:Deed {id: $d}) RETURN d.id", {"c": cid, "d": did}))


def talk_lines():
    from db import npc_scene
    return list(npc_scene._talk["lines"])


def clear_talk():
    from db import npc_scene
    del npc_scene._talk["lines"][:]


def mint(conn, kind, actor, victim, tag):
    from db import deeds
    now = deeds._now(conn)
    did = deeds.record(conn, kind, actor, victim_id=victim, minute=now,
                       deed_id=f"deed_{kind}_herald_probe_{tag}", crime_key="",
                       origin="play", text="a matter of the probe")
    return did


def run(conn):
    from db import herald, deeds, diplomacy as dp, household_roles as hr
    from db import finance_model as fm
    dp.ensure_schema(conn)
    pid = dp.player_id(conn)
    check("fixture: a player", bool(pid))
    pfort = hr.fort_of(conn, pid)
    check("fixture: the player stands in a fort", bool(pfort))
    herald.REQUESTS[:] = []
    herald.SYNC_LINES = True

    # On an unplayed world only the player's fort and his liege's fort have
    # their household staffed at birth (_birth_households); every other castle
    # staffs lazily on first approach, and boot's _rt_heralds already marked
    # the unstaffed courts in skip. Staff enough distinct NPC forts so both B's
    # far hall and G's separate NPC ruler have a busy court and a herald.
    from db import fresh_fixtures as ff
    from db.household_generator import ensure_castle_household
    ff.materialize_fort(conn, pfort)
    pnodes_init = herald.place_nodes(conn, pfort)
    ready_npc_forts = set()
    for r in herald._living_rulers(conn):
        if r == pid:
            continue
        f = hr.fort_of(conn, r)
        if not f or f in pnodes_init or (herald.place_nodes(conn, f) & pnodes_init):
            continue
        nsouls = len(herald.souls_in(conn, herald.place_nodes(conn, f)))
        if (herald.herald_of(conn, r) or herald.candidates(conn, r, strict=True)) and (
            3 <= nsouls <= herald.CAP_SOULS
        ):
            ready_npc_forts.add(f)
    if len(ready_npc_forts) < 2:
        for r in herald._living_rulers(conn):
            if len(ready_npc_forts) >= 2:
                break
            if r == pid:
                continue
            f = hr.fort_of(conn, r)
            if not f or f in ready_npc_forts or f in pnodes_init:
                continue
            if herald.place_nodes(conn, f) & pnodes_init:
                continue
            ensure_castle_household(conn, f)
            herald._edit(conn, lambda b, rc=r: b["skip"].pop(rc, None))
            nsouls = len(herald.souls_in(conn, herald.place_nodes(conn, f)))
            if (herald.herald_of(conn, r) or herald.candidates(conn, r, strict=True)) and (
                3 <= nsouls <= herald.CAP_SOULS
            ):
                ready_npc_forts.add(f)

    # ----------------------------------------------------------------- A
    print("A. the office")
    n = herald.ensure_heralds(conn)
    print(f"    (seated {n})")
    rulers = herald._living_rulers(conn)
    seated = {r: herald.herald_of(conn, r) for r in rulers}
    # NPC courts only: the PLAYER's herald waits for his own appointment
    # (ensure_heralds skips him; below, "appoint" seats it). The fixture above
    # leaves 2 NPC courts with a suitable adult, as 3 courts seated before.
    npc_seated = sum(1 for r, h in seated.items() if h and r != pid)
    check("rulers' courts have heralds", npc_seated >= 2,
          f"{npc_seated} of {len(rulers) - 1}")
    check("idempotent: a second top-up seats nobody", herald.ensure_heralds(conn) == 0)
    hp = herald.herald_of(conn, pid)
    if not hp:
        cands = herald.candidates(conn, pid)
        check("the player's court has someone to appoint", bool(cands))
        if cands:
            r = herald.appoint(conn, pid, cands[0]["cid"])
            check("appoint seats a herald", r.get("ok"), str(r))
            hp = herald.herald_of(conn, pid)
    check("the player has a herald", bool(hp))
    if not hp:
        return
    check("a seated herald costs the wage", herald.seat_wage(conn, pid) == fm.HERALD_WAGE)
    row = rows(conn, "MATCH (c:Character {id: $c}) RETURN coalesce(c.serves_cid, ''), c.roles",
               {"c": hp})[0]
    check("he is the lord's herald by the herald map and the role",
          herald._map(conn).get(pid) == hp and herald.HERALD_ROLE in (row[1] or []), str(row))
    check("serves_cid is NOT used: he is nobody's page", row[0] != pid, str(row))
    check("no soul is the lord's page-by-serves_cid for being a herald", not rows(
        conn, "MATCH (c:Character) WHERE c.serves_cid = $r AND 'Herald' IN c.roles "
              "RETURN c.id", {"r": pid}))
    others = [c for c in herald.candidates(conn, pid) if c["cid"] != hp]
    if others:
        r = herald.appoint(conn, pid, others[0]["cid"])
        check("the lord may replace his herald", r.get("ok")
              and herald.herald_of(conn, pid) == others[0]["cid"], str(r))
        check("the old herald is a herald no more",
              herald.HERALD_ROLE not in (rows(conn, "MATCH (c:Character {id: $c}) "
                                                    "RETURN c.roles", {"c": hp})[0][0] or []))
        hp = herald.herald_of(conn, pid)
    check("one herald to a lord", herald._map(conn).get(pid) == hp
          and list(herald._map(conn).values()).count(hp) == 1)
    # candidates: a courier is last, and a fort's only courier is never taken
    from db.household_generator import role_key_of
    bad = 0
    for r in rulers:
        cs = herald.candidates(conn, r)
        ranks = [c["rank"] for c in cs]
        if ranks != sorted(ranks):
            bad += 1
        fort = hr.fort_of(conn, r)
        res = hr._fort_resident_ids(conn, fort) if fort else set()
        cm = hr._char_map(conn, res)
        n_couriers = sum(1 for c in cm.values()
                         if not c["dead"] and role_key_of(c["roles"]) == "courier")
        if any(c["key"] == "courier" for c in cs if c["rank"] != 0) and n_couriers < 2:
            bad += 1
    check("candidates: couriers rank last and a lone courier is never offered", bad == 0, str(bad))
    # the doctor on a fully seated world is cheap and idempotent; a court with no
    # candidate is remembered, not re-searched
    skips = dict(herald._map(conn))
    dummy0 = [c for c in rulers if not herald.herald_of(conn, c)]
    herald.ensure_heralds(conn)
    sk = herald._hblob(dp.load_state(conn))["skip"]
    check("courts with no candidate are remembered (skip list)",
          all(c in sk for c in dummy0), f"{dummy0} vs {sk}")
    check("... and not re-searched inside the recheck window",
          herald.ensure_heralds(conn) == 0)
    # a dead lord's map entry is cleaned up by the doctor
    ghost = "ghost_lord_probe"
    herald._edit(conn, lambda b: b["of"].update({ghost: hp}))
    herald.ensure_heralds(conn)
    check("a departed lord's map entry is pruned", ghost not in herald._map(conn))
    check("... the real one stays", herald._map(conn).get(pid) == hp)
    dummy = [c for c in rulers if not herald.herald_of(conn, c)]
    if dummy:
        check("an unseated court costs nothing", herald.seat_wage(conn, dummy[0]) == 0)
    check("a stranger cannot be appointed",
          not herald.appoint(conn, pid, "nobody_here").get("ok"))

    # ----------------------------------------------------------------- B
    print("B. a cry in the lord's own hall")
    nodes = herald.place_nodes(conn, pfort)
    souls = herald.souls_in(conn, nodes)
    check("fixture: souls in the player's hall", len(souls) >= 3, str(len(souls)))
    rooms = [s for s in souls if rows(
        conn, "MATCH (c:Character {id: $c})-[:LOCATED_IN]->(l:LocationNode) "
              "RETURN l.id", {"c": s}) and rows(
        conn, "MATCH (c:Character {id: $c})-[:LOCATED_IN]->(l:LocationNode) "
              "RETURN l.id", {"c": s})[0][0] != pfort]
    check("fixture: some stand in rooms, not at the gate", bool(rooms))
    # a far hall of another ruler, disjoint from ours
    far = None
    for r in rulers:
        h = seated.get(r)
        if not h or r == pid:
            continue
        f = hr.fort_of(conn, h)
        if f and f not in nodes and not (herald.place_nodes(conn, f) & nodes):
            fsouls = herald.souls_in(conn, herald.place_nodes(conn, f))
            if len(fsouls) >= 2 and pid not in fsouls:
                far = (r, h, f, fsouls)
                break
    check("fixture: a far hall with a herald of its own", far is not None)
    d1 = mint(conn, "declared_war", far[0] if far else pid, pid, "d1")
    check("fixture: a deed minted", bool(d1))
    deeds.learn(conn, pid, d1, "told", deeds._now(conn), feel=False, queue=False)
    before = {s: knows(conn, s, d1) for s in souls}
    outside = [s for s in (far[3] if far else []) if s not in (far[0], pid)]
    stub = StubClient(json.dumps({"line": "Hear this, good people of the keep!"}))
    herald.CLIENT_OVERRIDE = stub
    clear_talk()
    r = herald.proclaim(conn, hp, d1, pfort)
    check("proclaim in his own hall is accepted and immediate",
          r.get("ok") and r.get("immediate"), str(r))
    heard = [s for s in souls if knows(conn, s, d1)]
    check("every soul in the hall knows the deed", len(heard) == len(souls),
          f"{len(heard)}/{len(souls)}")
    check("... including those in rooms and buildings", all(knows(conn, s, d1) for s in rooms))
    check("nobody in the far hall learned it",
          not any(knows(conn, s, d1) for s in outside if s not in souls))
    via = rows(conn, "MATCH (c:Character {id: $c})-[k:KNOWS_DEED]->(d:Deed {id: $d}) "
                     "RETURN k.via", {"c": rooms[0], "d": d1}) if rooms else []
    check("they learned by moot", bool(via) and via[0][0] == "moot", str(via))
    check("the model was asked exactly once", len(stub.calls) == 1 and len(herald.REQUESTS) == 1,
          f"{len(stub.calls)}/{len(herald.REQUESTS)}")
    if herald.REQUESTS:
        check("the facts are the house's record line",
              "declared war" in herald.REQUESTS[0]["facts"], herald.REQUESTS[0]["facts"])
    ln = talk_lines()
    check("the lord sees the herald's line", len(ln) == 1 and ln[0]["cid"] == hp
          and "Hear this" in ln[0]["text"], str(ln))
    check("the herald is free again (immediate cry leaves nothing riding)",
          not herald.riding(conn, hp))

    # a room of his own hall is the hall: immediate, no ride
    if rooms:
        room_id = rows(conn, "MATCH (c:Character {id: $c})-[:LOCATED_IN]->(l:LocationNode) "
                             "RETURN l.id", {"c": rooms[0]})[0][0]
        rr = herald.proclaim(conn, hp, d1, room_id)
        check("a room inside his own fort is cried at once (sub-place)",
              rr.get("ok") and rr.get("immediate") and rr.get("days") == 0, str(rr))
        check("... leaving nobody riding", not herald.riding(conn, hp))

    # ----------------------------------------------------------------- C
    print("C. a model that fails")
    d2 = mint(conn, "declared_war", far[0] if far else pid, pid, "d2")
    deeds.learn(conn, pid, d2, "told", deeds._now(conn), feel=False, queue=False)
    herald.CLIENT_OVERRIDE = StubClient(None)
    clear_talk()
    n0 = len(herald.REQUESTS)
    r = herald.proclaim(conn, hp, d2, pfort)
    check("the cry is accepted", r.get("ok"), str(r))
    check("the souls still learn it", all(knows(conn, s, d2) for s in souls))
    check("the model was tried once", len(herald.REQUESTS) == n0 + 1)
    check("no canned line is shown", talk_lines() == [], str(talk_lines()))
    herald.CLIENT_OVERRIDE = StubClient(json.dumps({"line": "Hear!"}))

    # ----------------------------------------------------------------- D
    print("D. refusals")
    d3 = mint(conn, "declared_war", far[0] if far else pid, pid, "d3")
    r = herald.proclaim(conn, hp, d3, pfort)
    check("a deed the lord does not know is refused", not r.get("ok"), str(r))
    deeds.learn(conn, pid, d3, "told", deeds._now(conn), feel=False, queue=False)
    conn.execute("MATCH (c:Character {id: $c}) SET c.is_dead = true", {"c": hp})
    r = herald.proclaim(conn, hp, d3, pfort)
    check("a dead herald is refused", not r.get("ok"), str(r))
    conn.execute("MATCH (c:Character {id: $c}) SET c.is_dead = false", {"c": hp})
    check("a place that is not is refused",
          not herald.proclaim(conn, hp, d3, "loc_nowhere").get("ok"))
    # away souls: not heard, not sent
    real_away = herald.away_set
    herald.away_set = lambda c, at_fort=None: {hp}
    try:
        r = herald.proclaim(conn, hp, d3, pfort)
        check("a herald away on the road / a post run is refused", not r.get("ok"), str(r))
    finally:
        herald.away_set = real_away
    gone = next((x for x in souls if x not in (pid, hp)), None)
    herald.away_set = lambda c, at_fort=None: {gone}
    try:
        check("a soul away (road, host, shire) is not taught",
              gone is not None and gone not in herald.souls_in(conn, nodes))
    finally:
        herald.away_set = real_away
    # a SECRET deed the lord chose to cry still has a record to read
    from db import deed_record
    sec = deeds.record(conn, "affair_ended", pid, partner_ids=(hp,), minute=deeds._now(conn),
                       deed_id="deed_affair_ended_herald_probe", crime_key="",
                       origin="play", text="a secret of the probe")
    if sec:
        deeds.learn(conn, pid, sec, "told", deeds._now(conn), feel=False, queue=False)
        check("the public record of a secret deed is empty (gate untouched)",
              not deed_record.lines(conn, None, [sec], as_you=False))
        check("the herald still has facts to cry, as the lord knows it",
              bool(herald._facts(conn, pid, sec)) and "you" not in
              " ".join(herald._facts(conn, pid, sec)).lower().split(),
              str(herald._facts(conn, pid, sec)))
    else:
        check("fixture: a secret deed minted", False)

    # ----------------------------------------------------------------- E
    print("E. a far place: he rides")
    if not far:
        check("(skipped: no far hall)", False)
        return
    _r, _h, ffort, fsouls = far
    # the herald stands in the player's hall; the far hall is elsewhere
    clear_talk()
    n0 = len(herald.REQUESTS)
    r = herald.proclaim(conn, hp, d3, ffort)
    check("the far cry is accepted", r.get("ok"), str(r))
    if not r.get("ok"):
        return
    check("it is not immediate and takes days", not r.get("immediate") and r.get("days", 0) >= 1,
          str(r))
    unaware = [s for s in fsouls if s not in souls and s not in (_r, pid)
               and not knows(conn, s, d3)]
    check("nobody there knows before he arrives",
          not any(knows(conn, s, d3) for s in unaware))
    check("the herald is out on a cry", bool(herald.riding(conn, hp)))
    # P6: the windows' view of it (herald_api): the cry in flight, and the
    # places he may be sent to - the lord's own seat first
    import herald_api
    cry = herald_api._cry_of(conn, herald.riding(conn, hp)[0])
    check("P6 the cry in flight names its place and its day",
          cry["place_id"] == ffort and cry["deed_id"] == d3 and cry["arrive_day"] > 0
          and cry["place_name"], str(cry))
    pl = herald_api._places(conn, pid)
    check("P6 the places start at his own seat",
          bool(pl) and pl[0]["seat"] and sum(1 for p in pl if p["seat"]) == 1, str(pl[:3]))
    check("P6 every place is a castle, town or village, once",
          len({p["id"] for p in pl}) == len(pl)
          and all(p["kind"] in ("a castle", "a fort", "a town", "a village") for p in pl), str(pl))
    from db import post_engine
    away_now = post_engine._travelling(conn)
    check("the post counts a herald riding a cry as away", hp in away_now)
    check("the post never picks him as a rider",
          post_engine._rider_for(conn, pfort, away_now) != hp)
    check("... nor as the round walker",
          post_engine._round_runner(conn, pfort, away_now) != hp)
    r2 = herald.proclaim(conn, hp, d3, pfort)
    check("a herald already out is refused", not r2.get("ok"), str(r2))
    check("the lord is absent: the model is not asked", len(herald.REQUESTS) == n0)
    STATE.update(far_ruler=_r, hp=hp, d3=d3, ffort=ffort, unaware=unaware,
                 arrive=r["days"] + dp._today(conn), pid=pid)


def run_reloaded(conn):
    from db import herald, diplomacy as dp
    print("F. a reload keeps the pending cry")
    if not STATE:
        check("(skipped: nothing pending)", False)
        return
    hp = STATE["hp"]
    herald.SYNC_LINES = True
    herald.CLIENT_OVERRIDE = StubClient(json.dumps({"line": "Hear!"}))
    check("the cry is still riding after the reopen", bool(herald.riding(conn, hp)))
    unaware = STATE["unaware"]
    today = dp._today(conn)
    dp.daily_step(conn, STATE["arrive"] - 1 if STATE["arrive"] - 1 > today else today)
    if STATE["arrive"] - 1 > today:
        check("one day short of arrival: nobody knows",
              not any(knows(conn, s, STATE["d3"]) for s in unaware))
    n0 = len(herald.REQUESTS)
    dp.daily_step(conn, STATE["arrive"])
    check("on arrival every soul of the far hall knows it",
          all(knows(conn, s, STATE["d3"]) for s in unaware))
    check("the herald is free again", not herald.riding(conn, hp))
    check("the lord was away: no model request on arrival", len(herald.REQUESTS) == n0)


def run_npc(conn):
    from db import herald, deeds, diplomacy as dp, household_roles as hr
    print("G. an NPC ruler's herald")
    pid = dp.player_id(conn)
    pfort = hr.fort_of(conn, pid)
    pnodes = herald.place_nodes(conn, pfort)
    pick = None
    for r in herald._living_rulers(conn):
        h = herald.herald_of(conn, r)
        if not h or r in (pid, STATE.get("far_ruler")):
            continue
        f = hr.fort_of(conn, h)
        if not f or herald.place_nodes(conn, f) & pnodes:
            continue
        sl = herald.souls_in(conn, herald.place_nodes(conn, f))
        if len(sl) >= 3:
            pick = (r, h, f, sl)
            break
    check("fixture: an NPC ruler with a herald and a busy hall", pick is not None)
    if not pick:
        return
    r, h, f, sl = pick
    victim = next((x for x in herald._living_rulers(conn) if x not in (r, pid, STATE.get("far_ruler"))), r)
    did = deeds.record(conn, "declared_war", r, victim_id=victim, minute=deeds._now(conn),
                       deed_id="deed_declared_war_herald_probe_g", crime_key="",
                       origin="play", text="a war of the probe")
    check("fixture: his war is minted", bool(did))
    listeners = [s for s in sl if s not in (r, victim)]
    check("nobody there knows yet", not any(knows(conn, s, did) for s in listeners))
    herald.CLIENT_OVERRIDE = StubClient(json.dumps({"line": "War!"}))
    n0 = len(herald.REQUESTS)
    cried = herald.daily_pass(conn, dp._today(conn) + 50)
    check("the daily pass has heralds cry", cried >= 1, str(cried))
    check("his herald cried it at his seat: the hall knows",
          all(knows(conn, s, did) for s in listeners),
          f"{sum(knows(conn, s, did) for s in listeners)}/{len(listeners)}")
    check("the lord is elsewhere: no model request", len(herald.REQUESTS) == n0)
    again = herald.daily_pass(conn, dp._today(conn) + 50)
    check("once a day: the same day cries nothing more", again == 0, str(again))
    # a birth is cried only for the ruler's OWN child; a deed he has not had and
    # is no party to is not cried by his herald
    rulers_now = set(herald._living_rulers(conn))
    mum = next((x for x in listeners if x not in rulers_now), None)
    if mum:
        bd = deeds.record(conn, "birth", mum, subject_ids=(r,), minute=deeds._now(conn),
                          deed_id="deed_birth_herald_probe", crime_key="", origin="play",
                          text="a birth of the probe")
        herald.daily_pass(conn, dp._today(conn) + 51)
        others = [x for x in listeners if x != mum]
        check("a birth that is not the ruler's own child is not cried",
              bool(bd) and not any(knows(conn, x, bd) for x in others))


def run_lapse(conn):
    from db import herald, deeds, diplomacy as dp
    print("H. a cry that lapses on the road")
    if not STATE:
        check("(skipped: nothing to lapse)", False)
        return
    hp, pid, ffort = STATE["hp"], STATE["pid"], STATE["ffort"]
    herald.SYNC_LINES = True
    herald.CLIENT_OVERRIDE = StubClient(json.dumps({"line": "Hear!"}))
    base = STATE["arrive"] + 5
    for n, (what, undo) in enumerate((
            ("herald is dead", lambda: conn.execute(
                "MATCH (c:Character {id: $c}) SET c.is_dead = false", {"c": hp})),
            ("lord is dead", lambda: conn.execute(
                "MATCH (c:Character {id: $c}) SET c.is_dead = false", {"c": pid})),
            ("herald is unseated", None))):
        did = mint(conn, "declared_war", pid, pid, f"h{n}")
        deeds.learn(conn, pid, did, "told", deeds._now(conn), feel=False, queue=False)
        r = herald.proclaim(conn, hp, did, ffort)
        if not r.get("ok"):
            check(f"fixture: cry sent ({what})", False, str(r))
            continue
        if n == 0:
            conn.execute("MATCH (c:Character {id: $c}) SET c.is_dead = true", {"c": hp})
        elif n == 1:
            conn.execute("MATCH (c:Character {id: $c}) SET c.is_dead = true", {"c": pid})
        else:
            herald._edit(conn, lambda b: b["of"].pop(pid, None))
        day = base + 20 * n
        dp.daily_step(conn, day)
        st = dp.load_state(conn)
        inst = st["instruments"].get(r["inst_id"]) or {}
        check(f"the cry lapses when the {what}", inst.get("state") == "void", str(inst.get("state")))
        far_soul = next((x for x in herald.souls_in(conn, herald.place_nodes(conn, ffort))
                         if x not in (pid, hp)), None)
        check(f"... and nobody learned it ({what})",
              far_soul is None or not knows(conn, far_soul, did))
        if undo:
            undo()
        else:
            herald.seat(conn, pid, hp)


def main():
    print("=== herald probe ===")
    db = kuzu.Database(world_paths.db_file())
    conn = kuzu.Connection(db)
    try:
        run(conn)
    finally:
        del conn
        db.close()
    db = kuzu.Database(world_paths.db_file())
    conn = kuzu.Connection(db)
    try:
        run_reloaded(conn)
        run_npc(conn)
        run_lapse(conn)
    finally:
        del conn
        db.close()
    print(f"\n=== {PASS} passed, {FAIL} failed ===")
    sys.exit(0 if FAIL == 0 else 1)


if __name__ == "__main__":
    main()
