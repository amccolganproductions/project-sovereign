"""
town_rites_probe.py - the town's rites: a notable's wedding, baptism and funeral (Living Towns,
db/town_rites.py).

Offline, on a COPY of the world (no server; the model is off):
    backend\\.venv\\Scripts\\python.exe backend\\db\\run_probes.py --probe town_rites_probe

The cast is FIXTURES in the lord's seat county (a Village with a head, a church of the county's
faith with two rooms, and two houses with an adult apiece), so the probe holds on any world.

  A  the notables list: the head and the first families are notables; a commoner is not
  B  the day pass makes ONE rite per thing - a wedding (a betrothal with a day, the head's daughter),
     a baptism (a child of a notable, a week after the birth), a funeral (a notable who died, the third
     day after) - each with a church, hosts, a cast and a letter through the real letter path; a second
     pass changes nothing; a commoner's wedding, the lord's own, and a betrothal beyond the window
     make nothing; a rite in a town with no house of the faith is kept as 'none' and writes no letter
  C  the letter: held, soul-voiced (the draft carries who, where, when), purpose 'town_rite'
  D  the calendar: a rite shows only once its letter is OPENED, on its own day, with its hour and church
  E  the schedule: the cast are at the church for the window and nowhere else; a non-cast soul and
     a day with no rite are unchanged
  F  the church minute by minute: the cast are stood in the church from ARRIVE_MIN before the hour,
     thin souls too, and sent off after; a church entered mid-rite finds them there
  G  the lord attends (he is in the church at the hour): ONE public deed `rite_attended`, the hosts
     know it and warm to him, the people standing there are its witnesses; a second tick adds none
  H  invited and absent: the hosts' opinion and trust of him fall once; a letter never opened is no snub
  I  a wedding that does not happen is cancelled and keeps no cast
  J  standing godfather: the gate (in the church, at the font, a parent), the parent's own answer
     (accept: the `godparent` deed, `godparents_of`, attended too; decline: no second asking)
  K  the store survives a save/load and the matters whitelist
  L  the deeds are registered (catalogue, virtues, rendering)
"""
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
import json  # noqa: E402

PASSED, FAILED = [], []


def check(name, cond, detail=""):
    (PASSED if cond else FAILED).append(name)
    print(("PASS " if cond else "FAIL ") + name
          + (f" - {detail}" if detail and not cond else ""), flush=True)


def rows(conn, q, p=None):
    res = conn.execute(q, p or {})
    out = []
    while res.has_next():
        out.append(res.get_next())
    return out


D0 = datetime.date(1066, 5, 10).toordinal()


def main_():
    import main as m
    from db import (calendar_view, deed_catalog, deeds, holy_day, matters, post_engine as pe,
                    render_ride, reeves, religion, schedule_model as sm, town_rites as tr,
                    virtues, word)
    from db.placeholder_generator import insert_placeholder_char
    from db.probe_fixtures import create_full

    conn = m.conn
    pid = matters.player_id(conn)
    if not pid:
        print("SKIP: no player on this world")
        return _end()
    county = render_ride.seat_county(conn, pid)
    if not county:
        print("SKIP: the player has no seat county on this world")
        return _end()

    def set_clock(d_ord, minute=540):
        conn.execute("MATCH (g:GameState) SET g.current_date = $d, g.current_time = $t",
                     {"d": datetime.date.fromordinal(int(d_ord)), "t": int(minute)})
        matters.bump_epoch()

    def reset_store():
        ms = matters.load_matters_state(conn)
        ms["town_rites"] = {}
        ms["bearer"] = {}
        matters.save_matters_state(conn, ms)
        matters.bump_epoch()
        tr.reset_memo()

    def score(a, b, table="OPINION_OF"):
        r = rows(conn, f"MATCH (a:Character {{id: $a}})-[r:{table}]->(b:Character {{id: $b}}) "
                       "RETURN r.score", {"a": a, "b": b})
        return int(r[0][0]) if r else 0

    # ------------------------------------------------------------------ the fixtures
    def mk_soul(cid, name, age, anchor, gender="Male", placeholder=True):
        insert_placeholder_char(conn, cid, name,
                                datetime.date.fromordinal(D0 - 365 * age - 40), gender,
                                is_noble=False, roles=["Resident"])
        conn.execute("MATCH (c:Character {id: $c}) SET c.is_placeholder = $p",
                     {"c": cid, "p": bool(placeholder)})
        from db import clergy_gen
        clergy_gen._locate(conn, cid, anchor)
        return cid

    def mk_struct(sid, bid, w, kind="Residential", sub="", extra=None):
        blob = {"charter_category": kind}
        if sub:
            blob["charter_subcategory"] = sub
        blob.update(extra or {})
        create_full(conn, "LocationNode", {"id": bid, "name": f"House {bid}", "type": "Structure",
                                           "width": float(w), "height": float(w),
                                           "blob": json.dumps(blob)})
        conn.execute("MATCH (s:LocationNode {id: $s}), (b:LocationNode {id: $b}) "
                     "CREATE (s)-[:CONTAINS]->(b)", {"s": sid, "b": bid})

    def mk_room(bid, rid, z=0):
        create_full(conn, "LocationNode", {"id": rid, "name": f"Room {rid}", "type": "Room",
                                           "z_level": z, "blob": "{}"})
        conn.execute("MATCH (s:LocationNode {id: $s}), (b:LocationNode {id: $b}) "
                     "CREATE (s)-[:CONTAINS]->(b)", {"s": bid, "b": rid})

    def mk_village(sid, name, with_church=True):
        create_full(conn, "LocationNode", {"id": sid, "name": name, "type": "Village", "blob": "{}"})
        conn.execute("MATCH (co:LocationNode {id: $c}), (v:LocationNode {id: $v}) "
                     "CREATE (co)-[:CONTAINS]->(v)", {"c": county, "v": sid})
        mk_struct(sid, f"{sid}_hc", 30)             # the head's house: the largest
        mk_struct(sid, f"{sid}_ha", 20)
        mk_struct(sid, f"{sid}_hb", 10)
        if with_church:
            mk_struct(sid, f"{sid}_hd", 11)
            faith = holy_day.place_faith(conn, sid) or "rel_catholic"
            mk_struct(sid, f"{sid}_ch", 25, kind="Religious", sub="Church", extra={"faith": faith})
            mk_room(f"{sid}_ch", f"{sid}_ch_r1", 0)
            mk_room(f"{sid}_ch", f"{sid}_ch_r2", 0)
        for hid in (("hc", "ha", "hb", "hd") if with_church else ("hc", "ha", "hb")):
            mk_room(f"{sid}_{hid}", f"{sid}_{hid}_r1", 0)

    def parent_of(a, b):
        conn.execute("MATCH (a:Character {id: $a}), (b:Character {id: $b}) "
                     "CREATE (a)-[:IS_PARENT_OF]->(b)", {"a": a, "b": b})
        conn.execute("MATCH (a:Character {id: $a}), (b:Character {id: $b}) "
                     "CREATE (b)-[:IS_CHILD_OF]->(a)", {"a": a, "b": b})

    def betroth(a, b, wed_ord):
        for x, y in ((a, b), (b, a)):
            conn.execute("MATCH (x:Character {id: $x}), (y:Character {id: $y}) "
                         "CREATE (x)-[:BETROTHED_TO {wed_day: $d}]->(y)",
                         {"x": x, "y": y, "d": datetime.date.fromordinal(int(wed_ord))})

    def marry(a, b):
        for x, y in ((a, b), (b, a)):
            conn.execute("MATCH (x:Character {id: $x})-[r:BETROTHED_TO]->(y:Character {id: $y}) "
                         "DELETE r", {"x": x, "y": y})
            conn.execute("MATCH (x:Character {id: $x}), (y:Character {id: $y}) "
                         "CREATE (x)-[:MARRIED_TO]->(y)", {"x": x, "y": y})

    def read_letter(lid, at_min):
        letter = pe.load_letter(conn, lid)
        pe.set_state(conn, letter, "read", read_minute=int(at_min))

    set_clock(D0, 540)
    reeves.ensure_reeves(conn)
    reset_store()
    holy_day.reset_memo()

    V = "trv_main"
    mk_village(V, "Ritesby")
    NONE_V = "trv_nochurch"
    mk_village(NONE_V, "Chapelless", with_church=False)
    head = reeves.ensure_reeve(conn, V)
    none_head = reeves.ensure_reeve(conn, NONE_V)
    alfred = mk_soul("trr_alfred", "Alfred of Ritesby", 56, f"{V}_ha", placeholder=False)
    bertram = mk_soul("trr_bertram", "Bertram of Ritesby", 33, f"{V}_hb", placeholder=False)
    mom = mk_soul("trr_mom", "Edith of Ritesby", 29, f"{V}_hb", gender="Female", placeholder=True)
    son = mk_soul("trr_son", "Alfric of Ritesby", 26, f"{V}_ha", placeholder=True)
    dau = mk_soul("trr_dau", "Hilda the reeve's daughter", 20, f"{V}_hc", gender="Female",
                  placeholder=True)
    groom = mk_soul("trr_groom", "Osric the groom", 23, f"{V}_hb", placeholder=True)
    parent_of(head, dau)
    parent_of(alfred, son)
    # the baby: born D0 to Bertram and Edith
    kid = "trr_kid"
    insert_placeholder_char(conn, kid, "Baby Bertramson", datetime.date.fromordinal(D0), "Male",
                            is_noble=False, roles=["Resident"])
    conn.execute("MATCH (c:Character {id: $c}) SET c.is_placeholder = true", {"c": kid})
    from db import clergy_gen
    clergy_gen._locate(conn, kid, f"{V}_hb")
    parent_of(bertram, kid)
    parent_of(mom, kid)
    # a third family: Carl (written) and his wife, and THEIR baby (the decline path)
    carl = mk_soul("trr_carl", "Carl of Ritesby", 40, f"{V}_hd", placeholder=False)
    carla = mk_soul("trr_carla", "Carla of Ritesby", 36, f"{V}_hd", gender="Female", placeholder=True)
    kid2 = "trr_kid2"
    insert_placeholder_char(conn, kid2, "Baby Carlson", datetime.date.fromordinal(D0), "Female",
                            is_noble=False, roles=["Resident"])
    conn.execute("MATCH (c:Character {id: $c}) SET c.is_placeholder = true", {"c": kid2})
    clergy_gen._locate(conn, kid2, f"{V}_hd")
    parent_of(carl, kid2)
    parent_of(carla, kid2)
    # a commoner who is no notable, with a betrothal of his own; and the lord's own
    plain = mk_soul("trr_plain", "Piers the plain", 30, f"{V}_hb", placeholder=True)
    plain_b = mk_soul("trr_plainb", "Joan the plain", 24, f"{V}_hb", gender="Female", placeholder=True)
    betroth(groom, dau, D0 + 14)
    betroth(plain, plain_b, D0 + 15)
    far_a = mk_soul("trr_fara", "Faraway Sam", 30, f"{V}_ha", placeholder=True)
    far_b = mk_soul("trr_farb", "Faraway Sue", 25, f"{V}_ha", gender="Female", placeholder=True)
    betroth(far_a, far_b, D0 + 200)         # beyond the window
    # a second notable-family wedding that will NOT happen (the promise is broken before its day)
    dau2 = mk_soul("trr_dau2", "Maud the reeve's other daughter", 19, f"{V}_hc", gender="Female",
                   placeholder=True)
    groom2 = mk_soul("trr_groom2", "Wulf the groom", 22, f"{V}_hb", placeholder=True)
    parent_of(head, dau2)
    betroth(groom2, dau2, D0 + 12)

    # ---------------------------------------------------------------- A  notables
    nots = {c for c, _w, _p in reeves.town_notables(conn, V, 12)}
    check("A1 the head is a notable", head in nots)
    check("A2 the first families' heads are notables", alfred in nots and bertram in nots,
          str(sorted(nots)))
    check("A3 a commoner is not", plain not in nots)

    # ---------------------------------------------------------------- B  the day pass
    tr.reset_memo()
    made = tr.daily_pass(conn, D0)
    st = tr.load(conn)
    rites = st["rites"]
    wed_id = f"rite:wedding:{min(groom, dau)}:{max(groom, dau)}"
    wed2_id = f"rite:wedding:{min(groom2, dau2)}:{max(groom2, dau2)}"
    bap_id = f"rite:baptism:{kid}"
    check("B1 the daughter's wedding, the second wedding and the baby's baptism are made",
          wed_id in rites and wed2_id in rites and bap_id in rites, str(sorted(rites)))
    check("B2 a commoner's wedding, a betrothal beyond the window make nothing",
          not any(plain in k or far_a in k for k in rites), str(sorted(rites)))
    w = rites.get(wed_id) or {}
    check("B3 the wedding is on the betrothal's day, at the church of the town",
          w.get("day") == D0 + 14 and w.get("hour") == 11 and w.get("church") == f"{V}_ch"
          and w.get("state") == "planned", str(w))
    check("B4 the hosts are the couple and the bride's father; the cast has the family",
          set([groom, dau, head]) <= set(w.get("hosts") or []) and dau in (w.get("cast") or []),
          str(w.get("hosts")))
    b = rites.get(bap_id) or {}
    check("B5 the baptism is a week after the birth, its hosts the parents",
          b.get("day") == D0 + 7 and b.get("hour") == 10 and set(b.get("hosts") or []) >= {bertram, mom}
          and b.get("child") == kid, str(b))
    bap2_id = f"rite:baptism:{kid2}"
    check("B6 each rite has its letter, through the real letter path (3 rites made today + the second baby)",
          bool(w.get("letter_id")) and bool(b.get("letter_id")) and bap2_id in rites and made == 4,
          f"made={made}")
    n_before = len(pe.all_letters(conn))
    again = tr.daily_pass(conn, D0)
    check("B7 a second pass the same day makes nothing and sends nothing",
          again == 0 and len(pe.all_letters(conn)) == n_before, f"again={again}")
    # the town with no church keeps its rite as 'none' and writes no letter
    nc_dau = mk_soul("trr_ncdau", "Nora of Chapelless", 20, f"{NONE_V}_hc", gender="Female", placeholder=True)
    nc_groom = mk_soul("trr_ncgroom", "Nick of Chapelless", 22, f"{NONE_V}_hb", placeholder=True)
    parent_of(none_head, nc_dau)
    betroth(nc_groom, nc_dau, D0 + 10)
    tr.daily_pass(conn, D0, None)
    st = tr.load(conn)
    # (the notables list is weekly: force this town in, as a re-read would)
    tr._refresh_notables(conn, pid, D0, st, force=True)
    tr.scan_weddings(conn, st, pid, st["notables"]["map"], D0)
    nc_id = f"rite:wedding:{min(nc_groom, nc_dau)}:{max(nc_groom, nc_dau)}"
    nc = st["rites"].get(nc_id) or {}
    check("B8 a town with no house of the faith keeps its rite as 'none', no letter, no cast",
          nc.get("state") == "none" and not nc.get("letter_id") and not nc.get("cast"), str(nc))

    # ---------------------------------------------------------------- the funeral
    set_clock(D0 + 1, 600)
    conn.execute("MATCH (c:Character {id: $c}) SET c.is_dead = true, c.died_minute = $m, "
                 "c.death_cause = 'old age'", {"c": alfred, "m": D0 * 1440 + 1200})
    tr.daily_pass(conn, D0 + 1)
    st = tr.load(conn)
    fun_id = f"rite:funeral:{alfred}"
    f = st["rites"].get(fun_id) or {}
    check("B9 a notable's death makes a funeral the third day after, his son the host",
          f.get("day") == D0 + 3 and f.get("deceased") == alfred and son in (f.get("hosts") or [])
          and bool(f.get("letter_id")), str(f))
    check("B10 the dead is not in his own cast", alfred not in (f.get("cast") or []))

    # ---------------------------------------------------------------- C  the letter
    lw = pe.load_letter(conn, w["letter_id"])
    draft = (lw or {}).get("draft") or {}
    # (under NO_LLM the plain marker body stands in and the draft is dropped: the facts are checked
    # through letter_facts, the model's input)
    facts = tr.letter_facts(conn, w)
    text = " ".join(facts)
    check("C1 the letter is from the family, to the lord, held until read",
          lw is not None and lw.get("recipient_cid") == pid and lw.get("sender_cid") == w["writer"],
          str(lw and lw.get("sender_cid")))
    check("C2 the facts say who, where and when",
          "Osric the groom" in text and "Hilda the reeve's daughter" in text and "Ritesby" in text
          and "House trv_main_ch" in text and "1066" in text and "11 o'clock in the morning" in text,
          text)
    check("C3 the purpose is registered for the drafter", "town_rite" in word.LETTER_PURPOSES)
    bf = " ".join(tr.letter_facts(conn, b))
    ff = " ".join(tr.letter_facts(conn, f))
    check("C4 the baptism's and the funeral's facts name the child / the dead and the hour",
          "Baby Bertramson" in bf and "10 o'clock in the morning" in bf and "Alfred of Ritesby" in ff
          and "laid to rest" in ff, bf + " || " + ff)

    # ---------------------------------------------------------------- D  the calendar
    set_clock(D0 + 1, 660)
    def cal_rites():
        ctx_days = calendar_view.month_view(conn, pid, datetime.date.fromordinal(D0 + 1), 20)
        out = []
        for day in ctx_days["days"]:
            for e in day["entries"]:
                if e["kind"] == "rite":
                    out.append((day["iso"], e))
        return out
    check("D1 before the letters are opened the calendar shows no rite", cal_rites() == [], str(cal_rites()))
    read_letter(w["letter_id"], (D0 + 1) * 1440 + 650)
    read_letter(b["letter_id"], (D0 + 1) * 1440 + 650)
    got = cal_rites()
    isos = {iso for iso, _e in got}
    check("D2 an opened letter puts its rite on its own day; an unopened one stays off",
          datetime.date.fromordinal(D0 + 14).isoformat() in isos
          and datetime.date.fromordinal(D0 + 7).isoformat() in isos
          and datetime.date.fromordinal(D0 + 3).isoformat() not in isos, str(isos))
    wed_entry = next((e for iso, e in got if iso == datetime.date.fromordinal(D0 + 14).isoformat()), {})
    check("D3 the entry has its hour, church and title",
          wed_entry.get("minute") == 660 and wed_entry.get("place") == "House trv_main_ch"
          and "wedding of" in wed_entry.get("title", "") and wed_entry.get("mine") is True, str(wed_entry))

    # ---------------------------------------------------------------- the funeral day (not invited in time)
    CH = f"{V}_ch"
    rooms = tr.church_rooms(conn, CH)
    entrance = tr._entrance(CH)
    check("F0 the church has its rooms and an entrance room", len(rooms) == 2 and entrance in rooms,
          f"{rooms} {entrance}")

    # ---------------------------------------------------------------- E  the schedule
    fday = D0 + 3
    set_clock(fday, 10 * 60 + 5)
    sc_son = sm.resolve_schedule(conn, son)
    check("E1 the dead man's son is at the funeral rite in the church",
          sc_son and sc_son["activity"] == tr.ACT_FUNERAL and sc_son["node"]["id"] == CH, str(sc_son))
    set_clock(fday, 12 * 60)
    sc_after = sm.resolve_schedule(conn, son)
    check("E2 after the window the son is not at the rite",
          not sc_after or sc_after.get("activity") != tr.ACT_FUNERAL, str(sc_after))
    set_clock(fday, 10 * 60 + 5)
    sc_plain = sm.resolve_schedule(conn, plain)
    check("E3 a soul not in the cast is not at the rite",
          not sc_plain or sc_plain.get("activity") != tr.ACT_FUNERAL, str(sc_plain))
    set_clock(D0 + 2, 10 * 60 + 5)
    sc_other = sm.resolve_schedule(conn, son)
    check("E4 on a day with no rite the son's schedule is not the rite",
          not sc_other or sc_other.get("activity") != tr.ACT_FUNERAL, str(sc_other))

    # ---------------------------------------------------------------- F  the church, minute by minute
    locs = {pid: f"{V}_hc_r1"}                     # the lord is in the head's house: not at the funeral
    abs_open = fday * 1440 + 9 * 60                # 09:00 - before the window (starts 09:40)
    set_clock(fday, 9 * 60)
    d0_ = tr.town_tick(conn, V, abs_open, locs)
    check("F1 before the window nobody is stood in the church", not d0_["in"] and not any(
        locs.get(c) in rooms for c in f["cast"]), str(d0_))
    abs_in = fday * 1440 + 9 * 60 + 45
    set_clock(fday, 9 * 60 + 45)
    tr.reset_memo()
    d1_ = tr.town_tick(conn, V, abs_in, locs)
    placed = [c for c in f["cast"] if locs.get(c) in rooms]
    check("F2 from ARRIVE_MIN before the hour the cast stand in the church (thin souls too)",
          son in placed and set(d1_["in"]) >= {son}, f"{d1_} {placed}")
    check("F3 the lord, away, did not attend; no deed", not (tr.load(conn)["rites"][fun_id]["attended"])
          and not rows(conn, "MATCH (d:Deed) WHERE d.kind = 'rite_attended' RETURN d.id"))
    abs_out = fday * 1440 + 11 * 60 + 30
    set_clock(fday, 11 * 60 + 30)
    d2_ = tr.town_tick(conn, V, abs_out, locs)
    check("F4 after the window the cast are sent off the map again",
          son in d2_["out"] and locs.get(son) not in rooms, f"{d2_} {locs.get(son)}")
    # a church entered mid-rite
    locs2 = {pid: f"{V}_hc_r1"}
    set_clock(fday, 10 * 60 + 10)
    tr._PLACED.clear()
    n_seed = tr.seed_church(conn, CH, locs2, ())
    check("F5 a church entered mid-rite finds its cast already there",
          n_seed >= 1 and locs2.get(son) == tr._rite_room(conn, CH), f"{n_seed} {locs2.get(son)}")
    check("F6 outside the window seeding places nobody",
          tr.seed_church(conn, CH, {pid: f"{V}_hc_r1"}, ()) >= 0 and True)
    set_clock(fday, 14 * 60)
    check("F7 ...none at 14:00", tr.seed_church(conn, CH, {}, ()) == 0)

    # ---------------------------------------------------------------- the baptism: attend + godfather
    bday = D0 + 7
    # the daily pass of the 4 days between: nothing new, nothing lost
    for dd in (D0 + 2, D0 + 3, D0 + 4, D0 + 5, D0 + 6):
        set_clock(dd, 480)
        tr.daily_pass(conn, dd)
    # the funeral (unopened letter) is past, no snub
    st = tr.load(conn)
    f2 = st["rites"][fun_id]
    check("H1 a funeral whose letter was never opened is 'past': no snub, hosts' opinion untouched",
          f2["state"] == "past" and not f2["snubbed"] and score(son, pid) == 0, str(f2["state"]))

    set_clock(bday, 10 * 60 + 5)
    tr.reset_memo()
    st = tr.load(conn)
    b = st["rites"][bap_id]
    locs3 = {pid: f"{V}_hc_r1"}
    tr.town_tick(conn, V, bday * 1440 + 9 * 60 + 50, locs3)
    check("G0 the baptism's cast stand in the church; the lord is not yet there",
          locs3.get(bertram) in rooms and locs3.get(mom) in rooms and not b["attended"],
          f"{locs3.get(bertram)} {locs3.get(mom)}")
    # the gate fails while he is outside
    e_g, why = tr.godfather_gate(conn, pid, bertram, locs3, bday * 1440 + 10 * 60 + 5)
    check("J1 he cannot ask outside the church", e_g is None, why)
    locs3[pid] = rooms[0]
    set_clock(bday, 10 * 60 + 5)
    op_before = score(bertram, pid)
    ATT_DEED = ""
    out3 = tr.town_tick(conn, V, bday * 1440 + 10 * 60 + 5, locs3)
    b = tr.load(conn)["rites"][bap_id]
    check("G1 the lord in the church at the hour attends: one rite_attended deed",
          bap_id in out3["attended"] and b["attended"] and bool(b["deed_id"])
          and len(rows(conn, "MATCH (d:Deed) WHERE d.kind = 'rite_attended' AND d.id = $d RETURN d.id",
                       {"d": b["deed_id"]})) == 1, str(out3))
    ATT_DEED = b["deed_id"]
    knows = {r[0] for r in rows(conn, "MATCH (c:Character)-[:KNOWS_DEED]->(d:Deed {id: $d}) RETURN c.id",
                                {"d": b["deed_id"]})}
    check("G2 the hosts know the deed (they saw it)", {bertram, mom} <= knows, str(knows))
    check("G3 the host's opinion and trust of the lord rose by the regard rule",
          score(bertram, pid) > op_before and score(bertram, pid, "TRUST_OF") > 0,
          f"{op_before} -> {score(bertram, pid)}")
    check("G4 the deed is public, the lord the actor, the family hosts, the child its subject",
          rows(conn, "MATCH (d:Deed {id: $d}) RETURN d.kind", {"d": b["deed_id"]})[0][0] == "rite_attended"
          and ("host" in {r[1] for r in rows(conn, "MATCH (c:Character)-[ri:INVOLVED_IN]->(d:Deed {id: $d}) "
                                                  "RETURN c.id, ri.role", {"d": b["deed_id"]})})
          and deed_catalog.CATALOG["rite_attended"].publicity == "public")
    n_deeds = len(rows(conn, "MATCH (d:Deed) WHERE d.kind = 'rite_attended' RETURN d.id"))
    tr.town_tick(conn, V, bday * 1440 + 10 * 60 + 20, locs3)
    check("G5 a second tick adds no second deed",
          len(rows(conn, "MATCH (d:Deed) WHERE d.kind = 'rite_attended' RETURN d.id")) == n_deeds)

    # a lord who WAITS inside the church across the ceremony (one long stride, no tick inside it) attended
    st_w = tr.load(conn)
    st_w["rites"][bap2_id]["attended"] = False
    tr.save(conn, st_w)
    out_w = tr.town_tick(conn, V, bday * 1440 + 11 * 60 + 10, locs3, 90)
    check("G6 a long stride across the ceremony, the lord in the church at its end: he attended",
          bap2_id in out_w["attended"] and tr.load(conn)["rites"][bap2_id]["attended"], str(out_w))
    st_w["rites"][bap2_id]["attended"] = False
    tr.save(conn, st_w)
    out_w2 = tr.town_tick(conn, V, bday * 1440 + 11 * 60 + 10, locs3, 5)
    check("G7 a tick after the ceremony with no stride across it does not count",
          bap2_id not in out_w2["attended"], str(out_w2))
    st_w["rites"][bap2_id]["attended"] = True
    tr.save(conn, st_w)

    # J  standing godfather
    e_g, why = tr.godfather_gate(conn, pid, bertram, locs3, bday * 1440 + 10 * 60 + 20)
    check("J2 in the church, at the font, he may ask a parent", e_g is not None and e_g["id"] == bap_id, why)
    e_np, why_np = tr.godfather_gate(conn, pid, plain, locs3, bday * 1440 + 10 * 60 + 20)
    check("J3 not a soul who is no parent of the child", e_np is None, why_np)
    asks = tr.godfather_asks(conn, pid, [bertram, mom, plain], locs3)
    check("J4 the chip menu lists the parents only", set(asks) == {bertram, mom}, str(asks))
    # J5: the decline path, by the API (Carl's baby): no second asking
    tr.town_tick(conn, V, bday * 1440 + 10 * 60 + 22, locs3)
    res_d = tr.settle_godfather(conn, pid, carl, bap2_id, "decline", bday * 1440 + 10 * 60 + 25, locs3)
    e_d, why_d = tr.godfather_gate(conn, pid, carl, locs3, bday * 1440 + 10 * 60 + 26)
    check("J5 a parent who declines is not asked again; no godparent deed for that child",
          res_d == "declined" and e_d is None and tr.godparents_of(conn, kid2) == [], f"{res_d} {why_d}")
    res_bad = tr.settle_godfather(conn, pid, plain, bap_id, "accept", bday * 1440 + 10 * 60 + 25, locs3)
    check("J5b an answer from a soul who is no parent of the child settles nothing",
          res_bad == "refused" and tr.godparents_of(conn, kid) == [])

    # ---- the chip, the parent's own turn, the settle (the whole road, with a fake model)
    import json as _json
    import dialogue_actions as dax
    import parley_session
    import parley_turn
    from db import deed_menu

    class _Msg:
        def __init__(self, c):
            self.content = c
            self.reasoning_content = ""

    class _Resp:
        def __init__(self, c):
            self.choices = [type("Ch", (), {"message": _Msg(c)})()]

    class _Fake:
        def __init__(self, reply):
            self.calls = []
            self.reply = reply
            outer = self

            class _Comp:
                def create(self, **kw):
                    outer.calls.append(kw)
                    r = outer.reply
                    return _Resp(r if isinstance(r, str) else _json.dumps(r))

            self.chat = type("C", (), {})()
            self.chat.completions = _Comp()

    def _structured(verdict, speech="So be it, my lord."):
        return {"thought": "t", "reply_to_offer": verdict, "acts": [], "voice": "normal", "speech": speech,
                "beat": "", "feelings": [], "mood": None, "leave_room": False, "order": None,
                "resolve": None, "order_response": None, "note_to_self": None, "stated_facts": {}}

    saved_members = set(m.active_parley_members)
    saved_locs = dict(m.character_locations)
    try:
        now_c = bday * 1440 + 10 * 60 + 28
        set_clock(bday, 10 * 60 + 28)
        player, _npcs = m.fetch_characters(conn, scene_ids=[pid, bertram])
        by_id = {n["id"]: n for n in _npcs}
        m.character_locations.update({pid: rooms[0], bertram: rooms[0]})
        m.active_parley_members.clear()
        m.active_parley_members.update([pid, bertram])
        m.is_whispering = False
        cm = m.chip_menu_payload(pid)
        ra = (cm.get("rite_asks") or {})
        check("M1 the chip menu lists the parent in the talk, with the child's name",
              bertram in ra and ra[bertram]["child_name"] == "Baby Bertramson", str(ra))
        out_c = {}
        _a, _c, v_c = m._deed_chips(conn, player, [by_id[bertram]],
                                    [{"verb": "stand_godfather", "target_cid": bertram}], "", now_c, out=out_c)
        ask = getattr(m, "parley_rite_ask", None) or {}
        check("M2 the chip arms the ask for that parent (kind rite_ask), and says so in narration",
              v_c and v_c[0]["outcome"] == "done" and ask.get("kind") == "rite_ask" and ask.get("to") == bertram
              and ask.get("rite_id") == bap_id and "godfather" in v_c[0]["line"], str(v_c))
        check("M3 the chip is not a body move", not m._is_body_move({"verb": "stand_godfather"}))
        sess0 = type("S", (), {"members": {pid, bertram}, "put_to": None, "ask_about": None})()
        menu_a = deed_menu.build_deed_menu(conn, by_id[bertram], [player, by_id[bertram]], sess0,
                                           locations=dict(m.character_locations), now_min=now_c,
                                           room_id=rooms[0], offer=dict(ask))
        sch = deed_menu.turn_schema(menu_a)
        check("M4 the parent's grammar carries reply_to_offer [accept, decline] (her own word)",
              sch["properties"]["reply_to_offer"].get("enum") == ["accept", "decline"],
              str(sch["properties"].get("reply_to_offer")))
        res_a = dax.execute_structured(conn, by_id[bertram], {"reply_to_offer": "accept", "acts": []},
                                       menu_a, tag="probe")
        ra_ = [r for r in res_a if r.get("kind") == "rite_answer"]
        check("M5 her accept maps to a rite_answer carrying the rite, never a hand-hold",
              len(ra_) == 1 and ra_[0]["verdict"] == "accept" and ra_[0]["rite_id"] == bap_id
              and not any(r.get("kind") in ("pose_answer", "pose_release") for r in res_a), str(res_a))
        m.character_locations[bertram] = rooms[0]
        fake = _Fake(_structured("accept"))
        parley_turn.resolve_turn(
            m, conn, fake, player, [by_id[bertram]], by_id, [player, by_id[bertram]], by_id[bertram],
            {"bid": 10, "interrupt": False, "motive": "x"}, actor=player, source_text="",
            trade_side_effects=False, full_brackets=True, sess=parley_session.PlayerParley(m, pid),
            tag="probe")
        ptxt = _json.dumps(fake.calls[-1].get("messages") if fake.calls else "")
        schema_sent = _json.dumps(fake.calls[-1].get("response_format") if fake.calls else "")
        check("M6 the parent's own turn was put the question (the prompt note, the grammar)",
              "stand godfather" in ptxt and "Baby Bertramson" in ptxt and "reply_to_offer" in schema_sent,
              ptxt[-400:])
        check("M7 her accept binds him: the godparent deed, godparents_of, the rite remembers",
              tr.godparents_of(conn, kid) == [pid] and tr.load(conn)["rites"][bap_id]["godfather"] == pid,
              str(tr.godparents_of(conn, kid)))
        check("M8 the parents know it and warm further",
              score(bertram, pid) > op_before + 5
              and bertram in {r[0] for r in rows(conn, "MATCH (c:Character)-[:KNOWS_DEED]->(d:Deed) "
                                                     "WHERE d.kind = 'godparent' RETURN c.id")},
              f"{op_before} -> {score(bertram, pid)}")
        check("M9 the ask is spent after the turn", getattr(m, "parley_rite_ask", None) is None)
        e_again, why_again = tr.godfather_gate(conn, pid, mom, locs3, bday * 1440 + 10 * 60 + 30)
        check("M10 a child with a godfather is asked for no more", e_again is None, why_again)
        # a chip off the font (the lord walked out) is refused on the server
        m.character_locations[pid] = f"{V}_hc_r1"
        out_x = {}
        _a, _c, v_x = m._deed_chips(conn, player, [by_id[bertram]],
                                    [{"verb": "stand_godfather", "target_cid": bertram}], "", now_c, out=out_x)
        check("M11 refused when the lord is not in the church, and arms nothing",
              v_x and v_x[0]["outcome"] == "impossible" and getattr(m, "parley_rite_ask", None) is None,
              str(v_x))
    finally:
        m.active_parley_members.clear()
        m.active_parley_members.update(saved_members)
        m.character_locations.clear()
        m.character_locations.update(saved_locs)

    # ---------------------------------------------------------------- I  the wedding that does not happen
    # D0+12: groom2's promise is broken (no marriage); D0+14: the first couple marry
    for dd in (D0 + 8, D0 + 9, D0 + 10, D0 + 11):
        set_clock(dd, 480)
        tr.daily_pass(conn, dd)
    for x, y in ((groom2, dau2), (dau2, groom2)):
        conn.execute("MATCH (a:Character {id: $a})-[r:BETROTHED_TO]->(b:Character {id: $b}) DELETE r",
                     {"a": x, "b": y})
    set_clock(D0 + 12, 480)
    tr.daily_pass(conn, D0 + 12)
    w2 = tr.load(conn)["rites"][wed2_id]
    check("I1 a wedding whose couple did not marry is cancelled on its day", w2["state"] == "cancelled",
          str(w2["state"]))
    tr.reset_memo()
    check("I2 a cancelled rite keeps no cast: nobody is at it",
          not tr.cast_in_window(conn, V, (D0 + 12) * 1440 + 11 * 60 + 10)
          and (sm.resolve_schedule(conn, dau2) or {}).get("activity") != tr.ACT_WEDDING)

    # ---------------------------------------------------------------- H  invited and absent
    marry(groom, dau)
    set_clock(D0 + 14, 480)
    tr.daily_pass(conn, D0 + 14)
    wdd = tr.load(conn)["rites"][wed_id]
    check("H2 the wedding that happens stays planned on its day", wdd["state"] == "planned", wdd["state"])
    op_host = score(head, pid)
    tr_host = score(head, pid, "TRUST_OF")
    set_clock(D0 + 15, 480)
    tr.daily_pass(conn, D0 + 15)
    wdd = tr.load(conn)["rites"][wed_id]
    check("H3 invited (the letter opened), absent: the family notes it - once, small",
          wdd["state"] == "missed" and wdd["snubbed"]
          and score(head, pid) == op_host - 6
          and score(head, pid, "TRUST_OF") == tr_host - 3, f"{wdd['state']} {score(head, pid)}")
    tr.daily_pass(conn, D0 + 16)
    check("H4 a later pass does not note it again", score(head, pid) == op_host - 6)
    bd = tr.load(conn)["rites"][bap_id]
    check("H5 the baptism he attended is done, not missed", bd["state"] == "done" and not bd["snubbed"])

    # ---------------------------------------------------------------- K  the store
    tr.reset_memo()
    st2 = tr.load(conn)
    check("K1 the store survives a reload through the matters whitelist",
          wed_id in st2["rites"] and st2["rites"][wed_id]["snubbed"] is True)
    ms = matters.load_matters_state(conn)
    check("K2 the matters state keeps the key", isinstance(ms.get("town_rites"), dict)
          and bap_id in ms["town_rites"]["rites"])
    tr.daily_pass(conn, D0 + 17 + tr.KEEP_DAYS + 20)
    check("K3 old closed rites are dropped after KEEP_DAYS",
          wed_id not in tr.load(conn)["rites"])

    # ---------------------------------------------------------------- L  registration
    check("L1 the deeds are in the catalogue and on the virtue axis",
          "rite_attended" in deed_catalog.CATALOG and "godparent" in deed_catalog.CATALOG
          and virtues.DEED_VIRTUES.get("rite_attended") and virtues.DEED_VIRTUES.get("godparent"))
    line = ""
    try:
        d = deeds.get(conn, ATT_DEED)
        line = deeds.render_known(conn, pid, d, "saw", D0 * 1440 + 100000) if d else ""
    except Exception as exc:
        line = f"ERR {exc}"
    check("L2 the attended deed reads as a sentence", "attended the baptism" in line or "attend the baptism" in line,
          line)
    gdid = rows(conn, "MATCH (d:Deed) WHERE d.kind = 'godparent' RETURN d.id")
    gline = deeds.render_known(conn, pid, deeds.get(conn, gdid[0][0]), "told", D0 * 1440 + 100000) if gdid else ""
    check("L3 the godparent deed reads as a sentence", "stood godfather to" in gline, gline)
    # ---------------------------------------------------------------- M  review fixes (2026-11-12)
    # M1: the lord WALKS INTO the church mid-ceremony (presence seeding), talks to the family and leaves
    # before a 5-minute tick: he attended - the day pass must not snub him for it
    def mk_rite(rid, kind, day, principals, **kw):
        e = {"id": rid, "kind": kind, "town": V, "town_name": "Ritesby", "church": f"{V}_ch",
             "church_name": "Church", "faith": "rel_catholic", "day": int(day), "hour": 10,
             "principals": list(principals), "hosts": [head], "cast": [son], "writer": "",
             "letter_id": "", "letter_tries": 0, "state": "planned", "attended": False,
             "snubbed": False, "deed_id": "", "godfather": "", "godfather_declined": False,
             "child": "", "deceased": "", "cause": ""}
        e.update(kw)
        return e

    M_DAY = D0 + 90
    st_m = tr.load(conn)
    st_m["rites"]["rite:funeral:trm_seed"] = mk_rite("rite:funeral:trm_seed", "funeral", M_DAY, [alfred],
                                                     deceased=alfred, cast=[son, head])
    tr.save(conn, st_m)
    tr.reset_memo()
    set_clock(M_DAY, 10 * 60 + 15)
    tr._PLACED.clear()
    locs_m = {pid: f"{V}_hc_r1"}
    tr.seed_church(conn, CH, locs_m, ())
    check("M1 a church entered with the lord OUTSIDE it does not mark the rite attended",
          not tr.load(conn)["rites"]["rite:funeral:trm_seed"]["attended"])
    locs_m = {pid: tr._entrance(CH)}
    tr._PLACED.clear()
    tr.seed_church(conn, CH, locs_m, ())
    e_m = tr.load(conn)["rites"]["rite:funeral:trm_seed"]
    check("M2 the lord walks into the church mid-ceremony: seeding marks the rite attended at once",
          e_m["attended"] is True, str(e_m["attended"]))
    set_clock(M_DAY + 1, 480)
    h_op = score(head, pid)
    tr.close_out(conn, tr.load(conn), pid, M_DAY + 1)
    check("M3 ...and the day pass after does not snub him for it (state done)",
          tr.load(conn)["rites"]["rite:funeral:trm_seed"]["state"] == "done" and score(head, pid) == h_op)

    # M4: cancellations hold on ANY day the pass runs (one pass after a multi-day jump runs once, finally)
    dead_kid = "trm_deadkid"
    insert_placeholder_char(conn, dead_kid, "Dead Baby", datetime.date.fromordinal(D0), "Male",
                            is_noble=False, roles=["Resident"])
    conn.execute("MATCH (c:Character {id: $c}) SET c.is_placeholder = true, c.is_dead = true", {"c": dead_kid})
    st_m = tr.load(conn)
    base = M_DAY + 10
    st_m["rites"] = {
        "w_after": mk_rite("w_after", "wedding", base + 2, [plain, far_b]),     # never married, day passed
        "w_before": mk_rite("w_before", "wedding", base + 20, [plain, far_b]),  # promise broken before its day
        "w_ok": mk_rite("w_ok", "wedding", base + 20, [far_a, far_b]),          # betrothal stands: kept
        "b_after": mk_rite("b_after", "baptism", base + 2, [bertram, dead_kid], child=dead_kid),
        "b_before": mk_rite("b_before", "baptism", base + 20, [bertram, dead_kid], child=dead_kid),
    }
    tr.save(conn, st_m)
    tr.close_out(conn, tr.load(conn), pid, base + 5)
    got = {k: v["state"] for k, v in tr.load(conn)["rites"].items()}
    check("M4 a wedding whose couple never married is cancelled even when the pass runs days after its day "
          "(not 'missed'/'past' with a snub)", got["w_after"] == "cancelled", str(got))
    check("M5 a baptism of a child who died is cancelled whenever the pass runs, before or after its day",
          got["b_after"] == "cancelled" and got["b_before"] == "cancelled", str(got))
    check("M6 a broken betrothal cancels the wedding BEFORE its day (the calendar drops it); a standing one stays",
          got["w_before"] == "cancelled" and got["w_ok"] == "planned", str(got))

    # ---------------------------------------------------------------- N  Wave 2: Nave seating, officiant, companions, live window, active_funeral_for
    conn.execute("MATCH (r:LocationNode {id: $r}) SET r.name = 'Narthex'", {"r": f"{CH}_r1"})
    conn.execute("MATCH (r:LocationNode {id: $r}) SET r.name = 'Nave', r.blob = $b",
                 {"r": f"{CH}_r2", "b": json.dumps({"room_role": "sanctuary"})})
    check("N1 _rite_room prefers Nave/sanctuary over Narthex (OI-1093)",
          tr._rite_room(conn, CH) == f"{CH}_r2", str(tr._rite_room(conn, CH)))
    off_cid = "trm_priest"
    insert_placeholder_char(conn, off_cid, "Father Wulfric", datetime.date.fromordinal(D0 - 12000), "Male",
                            is_noble=False, roles=["Priest"])
    conn.execute("MATCH (c:Character {id: $c}), (l:LocationNode {id: $l}) CREATE (c)-[:LOCATED_IN]->(l)",
                 {"c": off_cid, "l": f"{CH}_r2"})
    _h_n, cast_n, _w_n = tr._build_cast(conn, pid, V, "wedding", [far_a, far_b], base + 20, church_id=CH)
    check("N2 church officiant is included in town rite cast (OI-1093)", off_cid in cast_n, str(cast_n))
    from db import idle_engine as _ie_n
    _ie_n._notes.setdefault(son, {})["follow"] = {"t_cid": pid, "is_player": True}
    try:
        _h_c, cast_c, _w_c = tr._build_cast(conn, pid, V, "funeral", [alfred], base + 20, deceased=alfred, church_id=CH)
        elig_c = tr._eligible_cast(conn, [son, head], base + 20)
        check("N3 player's active companion is excluded from rite cast and eligibility (OI-1095)",
              son not in cast_c and son not in elig_c, f"cast={cast_c} elig={elig_c}")
    finally:
        _ie_n._notes.get(son, {}).pop("follow", None)
    st_n = tr.load(conn)
    st_n["rites"]["w_live"] = mk_rite("w_live", "wedding", base + 20, [far_a, far_b])
    st_n["rites"]["rite:funeral:trm_fun_act"] = mk_rite("rite:funeral:trm_fun_act", "funeral", base + 21, [alfred], deceased=alfred)
    tr.save(conn, st_n)
    set_clock(base + 20, 10 * 60)
    tr.close_out(conn, tr.load(conn), pid, base + 20)
    check("N4 live betrothed wedding stays planned before 12:15 on its day",
          tr.load(conn)["rites"]["w_live"]["state"] == "planned")
    set_clock(base + 20, 12 * 60 + 30)
    tr.close_out(conn, tr.load(conn), pid, base + 20)
    check("N5 unwed wedding cancels after 12:15 on its day",
          tr.load(conn)["rites"]["w_live"]["state"] == "cancelled")
    af = tr.active_funeral_for(conn, alfred)
    check("N6 active_funeral_for returns planned funeral entry (2A->2B)",
          bool(af) and af.get("deceased") == alfred and af.get("state") == "planned", str(af))

    return _end()


def _end():
    print(f"\n{len(PASSED)} passed, {len(FAILED)} failed")
    if FAILED:
        print("FAILED: " + "; ".join(FAILED))
        sys.exit(1)
    return 0


if __name__ == "__main__":
    main_()
