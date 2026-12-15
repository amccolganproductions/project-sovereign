"""
reeve_household_probe.py - the reeve's household (Towns - the missing pieces, B7).

Offline, on a COPY of the world (no server; the model is off):
    backend\\.venv\\Scripts\\python.exe backend\\db\\run_probes.py --probe reeve_household_probe

FIXTURE settlements in the lord's seat county (so it holds on any world):

  A  a TOWN's reeve minted into a house (reeves._mint_reeve): spouse, an heir (the strictly eldest
     child), a child of marrying age exactly when the parents' ages allow, a Clerk and two Servants;
     the clerk and servants are NOT kin (no spouse/parent edge, another surname)
  B  a CITY's mayor: the same, styled Mayor
  C  a VILLAGE head: spouse and kin only, no clerk, no servants
  D  the OTHER path: a head stamped at the bare settlement, the house raised later (reeves.raise_house)
     gives the same household
  E  no NULL string column on any soul of the houses (against an ordinary placeholder's own row)
  F  the KIN RULE (commit 93f0b321 reverted an earlier household for choosing the deposed head's wife;
     b75e68ef/b9b17580 fixed it): the head's spouse and children are in head_kin and never among the
     town's candidates; the clerk and servants are not in head_kin (they may be chosen);
     first_families skips the head's whole house and still names the other houses
  G  the clerk's day: at the Town Hall at 11:00 on a working day, not there on his faith's full day
     of rest; a village has no clerk; an ordinary head_house=None call adds no staff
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


def age_of(dob, today):
    if isinstance(dob, datetime.datetime):
        dob = dob.date()
    return today.year - dob.year - ((today.month, today.day) < (dob.month, dob.day))


def main_():
    import main as m
    from db import (clergy_gen, matters, religion, religion_catalog, render_ride,
                    reeve_choosing as rch, reeves, holy_day)
    from db import schedule_model as sm
    from db import placeholder_generator as pg
    from db.ages import ROMANCE_MIN
    from db.probe_fixtures import create_full

    conn = m.conn
    pid = matters.player_id(conn)
    county = render_ride.seat_county(conn, pid) if pid else None
    if not county:
        print("SKIP: no seat county on this world")
        return _end()
    today = rows(conn, "MATCH (g:GameState) RETURN g.current_date")[0][0] or datetime.date(1066, 3, 1)
    if isinstance(today, datetime.datetime):
        today = today.date()
    t_ord = today.toordinal()

    def mk_struct(sid, bid, w, kind="Residential", sub=""):
        blob = {"charter_category": kind}
        if sub:
            blob["charter_subcategory"] = sub
        create_full(conn, "LocationNode", {"id": bid, "name": f"Hall {bid}" if sub else f"House {bid}",
                                           "type": "Structure", "width": float(w),
                                           "height": float(w), "blob": json.dumps(blob)})
        conn.execute("MATCH (s:LocationNode {id: $s}), (b:LocationNode {id: $b}) "
                     "CREATE (s)-[:CONTAINS]->(b)", {"s": sid, "b": bid})

    def mk_place(sid, ntype, kind, with_house=True):
        blob = json.dumps({"kind": kind}) if kind else "{}"
        create_full(conn, "LocationNode", {"id": sid, "name": f"Fixtureby {sid}", "type": ntype,
                                           "blob": blob})
        conn.execute("MATCH (co:LocationNode {id: $c}), (v:LocationNode {id: $v}) "
                     "CREATE (co)-[:CONTAINS]->(v)", {"c": county, "v": sid})
        if with_house:
            build(sid, kind)

    def build(sid, kind):
        mk_struct(sid, f"{sid}_big", 30)                  # his house: the largest
        mk_struct(sid, f"{sid}_ha", 20)
        mk_struct(sid, f"{sid}_hb", 10)
        if kind in ("Town", "City"):
            mk_struct(sid, f"{sid}_hall", 15, kind="Civic",
                      sub="City Hall" if kind == "City" else "Town Hall")

    def mk_adult(cid, home):
        pg.insert_placeholder_char(conn, cid, f"Adult {cid}", pg.generate_dob(40, today), "Male")
        clergy_gen._locate(conn, cid, home)
        conn.execute("MATCH (c:Character {id: $c}) SET c.home_id = $h", {"c": cid, "h": home})

    def house_of(cid):
        r = rows(conn, "MATCH (c:Character {id: $c})-[:LOCATED_IN]->(l:LocationNode) RETURN l.id", {"c": cid})
        return r[0][0] if r else None

    def residents(house):
        return [r[0] for r in rows(conn, "MATCH (c:Character)-[:LOCATED_IN]->(:LocationNode {id: $h}) "
                                         "WHERE coalesce(c.is_dead, false) = false RETURN c.id ORDER BY c.id",
                                   {"h": house})]

    def props(cid):
        return rows(conn, "MATCH (c:Character {id: $c}) RETURN c.name, c.roles, c.dob, c.gender", {"c": cid})[0]

    def compose(head, house):
        """(spouse ids, children [(age, id)], clerks, servants, others) of the head's house."""
        spouses = {r[0] for r in rows(conn, "MATCH (a:Character {id: $c})-[:MARRIED_TO]-(b:Character) RETURN b.id", {"c": head})}
        kids = [(age_of(props(r[0])[2], today), r[0]) for r in rows(
            conn, "MATCH (a:Character {id: $c})-[:IS_PARENT_OF]->(b:Character) RETURN b.id", {"c": head})]
        clerks, servs, others = [], [], []
        for cid in residents(house):
            if cid == head or cid in spouses or cid in {k[1] for k in kids}:
                continue
            roles = list(props(cid)[1] or [])
            if "Clerk" in roles:
                clerks.append(cid)
            elif "Servant" in roles:
                servs.append(cid)
            else:
                others.append(cid)
        return spouses, kids, clerks, servs, others

    def surname(cid):
        return str(props(cid)[0]).rsplit(" ", 1)[-1]

    # ordinary placeholder row: which columns are legitimately null
    mk_place("rhp_ref", "Village", None, with_house=False)
    mk_struct("rhp_ref", "rhp_ref_h", 10)
    ref_id = "rhp_ref_soul"
    pg.insert_placeholder_char(conn, ref_id, "Ref Soul", pg.generate_dob(30, today), "Male")
    clergy_gen._locate(conn, ref_id, "rhp_ref_h")
    ref_null = {k for k, v in rows(conn, "MATCH (c:Character {id: $c}) RETURN c", {"c": ref_id})[0][0].items() if v is None}

    def null_strings(cids):
        bad = []
        for cid in cids:
            node = rows(conn, "MATCH (c:Character {id: $c}) RETURN c", {"c": cid})[0][0]
            for k, v in node.items():
                if v is None and k not in ref_null:
                    bad.append((cid, k))
        return bad

    def full_house_checks(label, head, house, kind, style):
        spouses, kids, clerks, servs, others = compose(head, house)
        hp = props(head)
        head_age = age_of(hp[2], today)
        check(f"{label}: head styled {style}", style in list(hp[1] or []))
        check(f"{label}: a spouse", len(spouses) == 1)
        sp_age = min((age_of(props(s)[2], today) for s in spouses), default=head_age)
        check(f"{label}: an heir, the strictly eldest child, born to both",
              len(kids) >= 1 and sorted(kids)[-1][0] > (sorted(kids)[-2][0] if len(kids) > 1 else -1),
              f"kids={sorted(kids)}")
        max_child = min(head_age, sp_age) - 15
        marry = [a for a, _c in kids if a >= ROMANCE_MIN]
        check(f"{label}: a child of marrying age exactly when the parents' ages allow it",
              bool(marry) == (max_child >= ROMANCE_MIN) and all(a <= max_child for a, _c in kids),
              f"kids={sorted(kids)} max_child={max_child}")
        if kind == "village":
            check(f"{label}: a village head has no clerk, no servants",
                  not clerks and not servs and not others, f"{clerks} {servs} {others}")
        else:
            check(f"{label}: one clerk and two servants", len(clerks) == 1 and len(servs) == 2,
                  f"{clerks} {servs}")
            kin_edges = rows(conn, "MATCH (a:Character)-[:MARRIED_TO|IS_PARENT_OF]-(b:Character) "
                                   "WHERE a.id IN $ids RETURN count(b)", {"ids": clerks + servs})[0][0]
            check(f"{label}: clerk and servants are not kin (no edge, another surname)",
                  kin_edges == 0 and all(surname(c) != surname(head) for c in clerks + servs))
        return spouses, kids, clerks, servs

    # -------------------------------------------------------------- A, B, C: the mint path
    mk_place("rhp_town", "Settlement", "Town")
    mk_place("rhp_city", "Settlement", "City")
    mk_place("rhp_vill", "Village", None)
    for sid in ("rhp_town", "rhp_city", "rhp_vill"):
        mk_adult(f"{sid}_n1", f"{sid}_ha")
        mk_adult(f"{sid}_n2", f"{sid}_hb")
    got = {}
    for tag, sid, kind, style in (("A town", "rhp_town", "town", "Reeve"),
                                  ("B city", "rhp_city", "city", "Mayor"),
                                  ("C village", "rhp_vill", "village", "Reeve")):
        head = reeves.ensure_reeve(conn, sid)
        house = house_of(head)
        check(f"{tag}: the head lives in the big house", house == f"{sid}_big", str(house))
        got[sid] = (head, house) + full_house_checks(tag, head, house, kind, style)

    # -------------------------------------------------------------- D: the raise_house path
    mk_place("rhp_raise", "Settlement", "Town", with_house=False)
    head_d = reeves.ensure_reeve(conn, "rhp_raise")
    check("D: the head stands at the bare settlement (no house yet)", house_of(head_d) == "rhp_raise")
    build("rhp_raise", "Town")
    mk_adult("rhp_raise_n1", "rhp_raise_ha")
    mk_adult("rhp_raise_n2", "rhp_raise_hb")
    ok_d = reeves.raise_house(conn, "rhp_raise_big", today)
    check("D: raise_house takes the head's house", ok_d is True)
    got["rhp_raise"] = (head_d, "rhp_raise_big") + full_house_checks(
        "D raise_house town", head_d, "rhp_raise_big", "town", "Reeve")
    again = reeves.raise_house(conn, "rhp_raise_big", today)
    check("D: asking again makes no second household", len(residents("rhp_raise_big")) ==
          len(set(residents("rhp_raise_big"))) and len(compose(head_d, "rhp_raise_big")[2]) == 1,
          str(again))

    # -------------------------------------------------------------- E: no NULL strings
    allsouls = []
    for sid, v in got.items():
        allsouls += residents(v[1])
    check("E: no NULL string column on any soul of the houses", not null_strings(allsouls),
          str(null_strings(allsouls)[:5]))

    # -------------------------------------------------------------- F: the kin rule
    for sid, v in got.items():
        head, house, spouses, kids, clerks, servs = v
        kin = rch.head_kin(conn, head)
        fam = set(spouses) | {k[1] for k in kids}
        check(f"F {sid}: spouse and children are the head's close kin", fam <= kin, f"{fam - kin}")
        check(f"F {sid}: clerk and servants are not kin (and may be chosen)",
              not (set(clerks) | set(servs)) & kin
              and all(rch._eligible(conn, c, today) for c in clerks),
              f"{(set(clerks) | set(servs)) & kin}")
        cand = {c for c, _w in rch.candidates(conn, sid, {head}, t_ord)}
        check(f"F {sid}: the town never chooses the head's kin", not cand & (fam | {head}), f"{cand & fam}")
        ff = [c for c, _r, _b in reeves.first_families(conn, sid)]
        check(f"F {sid}: first_families skips the head's house", not set(ff) & set(residents(house)),
              f"{ff}")
        others = {f"{sid}_n1", f"{sid}_n2"}
        check(f"F {sid}: first_families still names the other houses", others <= set(ff), f"{ff}")

    # -------------------------------------------------------------- G: the clerk's day
    full = None
    for rid in sorted(religion_catalog.CATALOG):
        wd = holy_day.weekly_day(rid)
        if wd and not wd["secret"] and wd["rest"] == "full":
            full = (rid, wd["weekday"])
            break
    check("G: a faith with a weekly day of full rest exists", full is not None)
    if full:
        rid, weekday = full
        work_day = rest_day = None
        d = datetime.date(1066, 3, 1)
        for i in range(60):
            dd = d + datetime.timedelta(days=i)
            if holy_day.day_of(rid, dd) is None and work_day is None:
                work_day = dd
            if rest_day is None and dd.weekday() == weekday and holy_day.day_of(rid, dd) \
                    and not holy_day.day_of(rid, dd)["feast"]:
                rest_day = dd
        check("G: a working day and a day of rest found", work_day is not None and rest_day is not None)
        if work_day and rest_day:
            for sid, kind in (("rhp_town", "Town"), ("rhp_city", "City"), ("rhp_raise", "Town")):
                if not got[sid][4]:
                    check(f"G {sid}: the town head's house holds a clerk to test", False)
                    continue
                clerk = got[sid][4][0]
                religion.follow(conn, clerk, rid)
                hall = f"{sid}_hall"
                if sid == "rhp_raise":
                    hall = "rhp_raise_hall"
                res = {}
                for tag, day in (("work", work_day), ("rest", rest_day)):
                    conn.execute("MATCH (g:GameState) SET g.current_date = $d, g.current_time = $t",
                                 {"d": day, "t": 11 * 60})
                    sm.reset_memo() if hasattr(sm, "reset_memo") else None
                    res[tag] = sm.resolve_schedule(conn, clerk)
                node = lambda r: ((r or {}).get("node") or {}).get("id")  # noqa: E731
                check(f"G {sid}: the clerk is at the hall at 11:00 on a working day",
                      node(res["work"]) == hall, str(res["work"]))
                check(f"G {sid}: not at the hall on his faith's day of rest",
                      node(res["rest"]) != hall, str(res["rest"]))
            conn.execute("MATCH (g:GameState) SET g.current_date = $d, g.current_time = $t",
                         {"d": work_day, "t": 11 * 60})
            if got["rhp_town"][5]:
                servant = got["rhp_town"][5][0]
                religion.follow(conn, servant, rid)
                conn.execute("MATCH (g:GameState) SET g.current_date = $d, g.current_time = $t",
                             {"d": rest_day, "t": 11 * 60})
                rs = sm.resolve_schedule(conn, servant)
                check("G: a servant keeps the townsfolk's day of rest (not at the hall)",
                      rs is not None and ((rs.get("node") or {}).get("id")) != "rhp_town_hall",
                      str(rs))
            else:
                check("G: the town head's house holds servants to test", False)
    # -------------------------------------------------------------- H: the review's fixes (11-12 night, F5)
    from db import venue_life
    # H1. seat_stamped (the settlement endpoint stamps an unbuilt town's charter) PEOPLES the house it
    # moves the reeve into - not him alone in an empty house that _unpeopled_structures then skips.
    mk_place("rhp_stamp", "Settlement", "Town", with_house=False)
    head_h = reeves.ensure_reeve(conn, "rhp_stamp")
    check("H1: the head of a not-yet-built town stands at the bare settlement", house_of(head_h) == "rhp_stamp")
    build("rhp_stamp", "Town")
    moved = reeves.seat_stamped(conn, "rhp_stamp")
    check("H1: seat_stamped moves him into the big house", moved == "rhp_stamp_big" and house_of(head_h) == "rhp_stamp_big",
          f"{moved} {house_of(head_h)}")
    sp_h, kids_h, clerks_h, servs_h, _oth_h = compose(head_h, "rhp_stamp_big")
    check("H1: ...and the house is peopled with HIS household (spouse, heir, a clerk, two servants)",
          len(sp_h) == 1 and len(kids_h) >= 1 and len(clerks_h) == 1 and len(servs_h) == 2,
          f"{sp_h} {kids_h} {clerks_h} {servs_h}")
    n_h = len(residents("rhp_stamp_big"))
    reeves.seat_stamped(conn, "rhp_stamp")
    reeves.raise_house(conn, "rhp_stamp_big", today)
    check("H1: asking again peoples nothing twice", len(residents("rhp_stamp_big")) == n_h,
          f"{n_h} -> {len(residents('rhp_stamp_big'))}")
    # H1b. a house ALREADY lived in (the seat county's random peasants are placed before its reeve is):
    # he moves in, no second household is made on top of the first.
    mk_place("rhp_lived", "Settlement", "Town", with_house=False)
    head_l = reeves.ensure_reeve(conn, "rhp_lived")
    build("rhp_lived", "Town")
    for i in range(3):
        mk_adult(f"rhp_lived_p{i}", "rhp_lived_big")
    before_l = set(residents("rhp_lived_big"))
    reeves.seat_stamped(conn, "rhp_lived")
    after_l = set(residents("rhp_lived_big"))
    check("H1b: a house already holding a family takes the reeve and no second household",
          house_of(head_l) == "rhp_lived_big" and after_l == before_l | {head_l}, f"{before_l} {after_l}")
    # H2. the reeve's Clerk keeps the hall's rolls: no taproom dinner roll (schedule_model gives him his
    # own noon), like the reeve and the sheriff
    check("H2: a Clerk is a noon-posted calling; a plain resident is not",
          venue_life.noon_posted(["Clerk"]) is True and venue_life.noon_posted(["Resident"]) is False
          and venue_life.noon_posted(["Reeve"]) is True)
    # H3. the heir rolls from RMIN+1 when two marrying-age children can fit, so the younger one always does
    seen_two = 0
    for i in range(40):
        hid, hh = f"rhp_h3_{i}", f"rhp_ref_h3_{i}"
        mk_struct("rhp_ref", hh, 30)
        pg.insert_placeholder_char(conn, hid, f"Head {hid}", pg.generate_dob(ROMANCE_MIN + 17, today), "Male")
        clergy_gen._locate(conn, hid, hh)
        pg.generate_placeholder_household(conn, hh, today, leader_id=hid, seed_key=f"h3|{i}", head_house="town")
        spo, kids3, _c3, _s3, _o3 = compose(hid, hh)
        sp_age3 = min((age_of(props(s)[2], today) for s in spo), default=ROMANCE_MIN + 17)
        max_c = min(ROMANCE_MIN + 17, sp_age3) - 15
        if max_c >= ROMANCE_MIN + 1:
            seen_two += 1
            marry3 = [a for a, _c in kids3 if a >= ROMANCE_MIN]
            check(f"H3 seed {i}: two marrying-age children (max child age {max_c})", len(marry3) >= 2,
                  f"kids={sorted(kids3)}")
    check("H3: the fixture reached houses where two marrying-age children fit", seen_two >= 5, str(seen_two))
    # an ordinary call (no head_house) adds no staff
    mk_place("rhp_plain", "Village", None, with_house=False)
    mk_struct("rhp_plain", "rhp_plain_h", 20)
    pg.insert_placeholder_char(conn, "rhp_plain_head", "Plain Head", pg.generate_dob(45, today), "Male")
    clergy_gen._locate(conn, "rhp_plain_head", "rhp_plain_h")
    fam = pg.generate_placeholder_household(conn, "rhp_plain_h", today, leader_id="rhp_plain_head",
                                            seed_key="rhp_plain")
    check("G: an ordinary household (head_house None) has no clerk and no servants",
          not any(x["role"] in ("Clerk", "Servant") for x in fam))
    # BF 12-02: no placeholder child without a co-parent, living or dead; a dead one never lives there
    orphaned, dead_in, seen_dead, kids_seen = [], [], 0, 0
    for i in range(40):
        hh = f"rhp_bf_{i}"
        mk_struct("rhp_plain", hh, 20)
        fam_b = pg.generate_placeholder_household(conn, hh, today, seed_key=f"bf|{i}")
        for m in fam_b:
            if m["role"] != "Child":
                continue
            kids_seen += 1
            ps = rows(conn, "MATCH (c:Character {id: $c})-[:IS_CHILD_OF]->(p:Character) "
                            "RETURN p.id, coalesce(p.is_dead, false)", {"c": m["id"]})
            if len(ps) < 2:
                orphaned.append((hh, m["id"], ps))
            for pid, dead in ps:
                if dead:
                    seen_dead += 1
                    if rows(conn, "MATCH (c:Character {id: $c})-[:LOCATED_IN]->(:LocationNode {id: $h}) "
                                  "RETURN c.id", {"c": pid, "h": hh}):
                        dead_in.append((hh, pid))
    check("BF: every placeholder child has two parents, living or dead (40 houses)",
          kids_seen > 0 and not orphaned, f"kids={kids_seen} {orphaned[:3]}")
    check("BF: a dead co-parent never lives in the house", not dead_in, str(dead_in[:3]))
    check("BF: the fixture met a house with a buried co-parent", seen_dead > 0, str(seen_dead))
    _end()


def _end():
    try:
        import main as m
        m.conn.close()
        m.db.close()
    except Exception:
        pass
    print(f"\n{len(PASSED)} passed, {len(FAILED)} failed")
    if FAILED:
        print("FAILED:")
        for f in FAILED:
            print(f"  {f}")
        sys.exit(1)


if __name__ == "__main__":
    main_()
