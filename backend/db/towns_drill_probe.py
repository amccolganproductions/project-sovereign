"""
towns_drill_probe.py - the Towns book's drill-ins (db/towns_book.place_view, GET /api/towns/place/<id>;
Towns missing pieces B10, 2026-11-12).

Run through the runner (it hands this probe a pristine world copy):
    backend/.venv/Scripts/python.exe backend/db/run_probes.py --probe towns_drill_probe

Checks:
  D1. a place outside the seat county gives None (the endpoint's 404); the seat gives a view;
  D2. the head's circle: the household is post_engine._head_household less the head, the notables are
      reeves.town_notables', no soul twice, the head and the lord never in it, every soul alive;
  D3. AN UNMET HEAD'S NAME IS NOT SHOWN: with neither edge his name is nowhere in the book or the page;
      a face met (HAS_MET) with no name told (no KNOWS_NAME) still shows no name (the old _known_set
      leak); once KNOWS_NAME is added the name appears. The same for a soul of the circle;
  D4. the places: exactly the place's non-Residential Structure nodes, each with its title; a keeper the
      lord does not know has name '' and his name is nowhere in the page; known, he is named;
  D5. the matters: of a docket (a card naming the place, a card naming another place, a petition of a
      soul who lives here, one of a soul who lives elsewhere) exactly the two that belong are listed,
      with their ids; the real docket reads without error;
  D6. the works of a town page are town works; A VILLAGE PAGE OFFERS NO CASTLE WORK (nor a town's), and
      neither does a town page, even with the county's fort standing;
  D7. one work at a time per county: an active castle work shows on a town page as the builders being
      elsewhere (named), never as progress here, and every offer is closed by it; an active town work
      shows here with its weeks;
  D8. ordering from the book is the real call: finance_works.start_work with the page's title_id,
      county_id and key opens that work and the page then shows it in hand, its first instalment paid;
  D9. every work of the catalogue is placed: town, village or castle, exactly one.
"""
import json
import os
import sys
import time

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.dirname(HERE))
os.environ.setdefault("SOVEREIGN_NO_LLM", "1")

import kuzu  # noqa: E402
from db import clergy_gen  # noqa: E402
from db import econ  # noqa: E402
from db import finance_works as fw  # noqa: E402
from db import name_knowledge  # noqa: E402
from db import post_engine  # noqa: E402
from db import reeves  # noqa: E402
from db import render_ride  # noqa: E402
from db import towns_book  # noqa: E402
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
        print(f"  FAIL  {label}  {str(detail)[:600]}")


def _rows(conn, q, p=None):
    res = conn.execute(q, p or {})
    out = []
    while res.has_next():
        out.append(res.get_next())
    return out


def _one(conn, q, p=None):
    r = _rows(conn, q, p)
    return r[0] if r else None


def _forget(conn, pid, cid):
    """The lord forgets this soul: his KNOWS_NAME and HAS_MET edges to him go (directed deletes)."""
    for q in ("MATCH (a:Character {id: $a})-[r:KNOWS_NAME]->(b:Character {id: $b}) DELETE r",
              "MATCH (a:Character {id: $a})-[r:HAS_MET]->(b:Character {id: $b}) DELETE r",
              "MATCH (b:Character {id: $b})-[r:HAS_MET]->(a:Character {id: $a}) DELETE r"):
        conn.execute(q, {"a": pid, "b": cid})


def _meet(conn, pid, cid):
    """A face met, no name told: one HAS_MET edge, as a parley with a stranger leaves it."""
    conn.execute("MATCH (a:Character {id: $a}), (b:Character {id: $b}) CREATE (a)-[:HAS_MET]->(b)",
                 {"a": pid, "b": cid})


def _name_of(conn, cid):
    return ((_one(conn, "MATCH (c:Character {id: $id}) RETURN c.name", {"id": cid}) or [""])[0]) or ""


def _circle_all(pv):
    return pv["circle"]["household"] + pv["circle"]["notables"]


def run_probe(conn):
    row = _one(conn, "MATCH (c:Character) WHERE 'Player' IN c.roles RETURN c.id ORDER BY c.id LIMIT 1")
    if not row:
        print("SKIP: no player on this world")
        return
    pid = row[0]
    county = render_ride.seat_county(conn, pid)
    if not county:
        print("SKIP: the player has no seat county on this world")
        return
    places = _rows(conn,
                   "MATCH (co:LocationNode {id: $id})-[:CONTAINS]->(s:LocationNode) "
                   "WHERE s.type = 'Settlement' OR s.type = 'Village' RETURN s.id, s.type ORDER BY s.id",
                   {"id": county})
    if not places:
        print("SKIP: the seat county holds no town or village")
        return
    for sid, _t in places:
        reeves.reeve_of(conn, sid, create=True)      # the fixture: every place has a head (on the copy)
    book = towns_book.view(conn, pid)
    seat = book["places"][0]
    town = next((p for p in book["places"] if p["kind"] != "Village"), None)
    village = next((p for p in book["places"] if p["kind"] == "Village"), None)
    print(f"  (county {county}: {len(book['places'])} places; seat {seat['name']} {seat['kind']}; "
          f"town {town and town['name']}; village {village and village['name']})")

    print("\nD1. which places the book opens")
    t0 = time.perf_counter()
    pv = towns_book.place_view(conn, pid, seat["id"])
    dt = time.perf_counter() - t0
    print(f"  (place_view of the seat: {dt * 1000:.0f} ms; circle {len(_circle_all(pv or {'circle': {'household': [], 'notables': []}}))}, "
          f"places {len((pv or {}).get('places') or [])}, matters {len((pv or {}).get('matters') or [])})")
    check("D1: the seat opens", isinstance(pv, dict) and pv.get("id") == seat["id"], pv)
    _o, _td = econ.world_date(conn)
    for label, fn in (("circle", lambda: towns_book._circle(conn, pid, seat["id"], (seat.get("head") or {}).get("cid") or "", _td)),
                      ("places", lambda: towns_book._places(conn, pid, seat["id"], _td)),
                      ("matters (docket cached)", lambda: towns_book._matters(conn, pid, seat["id"])),
                      ("works", lambda: towns_book._works(conn, pid, county, seat["kind"]))):
        t1 = time.perf_counter()
        fn()
        print(f"  (measure: {label} {(time.perf_counter() - t1) * 1000:.0f} ms)")
    other = _one(conn,
                 "MATCH (co:LocationNode)-[:CONTAINS]->(s:LocationNode) "
                 "WHERE (s.type = 'Settlement' OR s.type = 'Village') AND co.id <> $c "
                 "RETURN s.id ORDER BY s.id LIMIT 1", {"c": county})
    if other:
        check("D1: a town of another county gives None", towns_book.place_view(conn, pid, other[0]) is None)
    check("D1: an unknown id gives None", towns_book.place_view(conn, pid, "no_such_place_d1") is None)
    import towns_api
    from fastapi import HTTPException
    towns_api.configure(conn)
    try:
        towns_api.get_towns_place("no_such_place_d1")
        check("D1: the endpoint answers 404 for it", False, "no exception")
    except HTTPException as exc:
        check("D1: the endpoint answers 404 for it", exc.status_code == 404, exc.status_code)

    print("\nD2. the head's circle")
    head_cid = (seat.get("head") or {}).get("cid") or ""
    hh_truth = set(post_engine._head_household(conn, seat["id"])) - {head_cid}
    nb_truth = [n[0] for n in reeves.town_notables(conn, seat["id"], limit=12)]
    circle = _circle_all(pv)
    cids = [p["cid"] for p in circle]
    alive = {r[0] for r in _rows(conn, "MATCH (c:Character) WHERE c.id IN $ids AND "
                                       "coalesce(c.is_dead, false) = false RETURN c.id", {"ids": cids})}
    print(f"  (household {len(pv['circle']['household'])}: "
          f"{[(p['label'], p['what']) for p in pv['circle']['household']][:6]})")
    print(f"  (notables {len(pv['circle']['notables'])}: "
          f"{[(p['label'], p['what']) for p in pv['circle']['notables']][:8]})")
    hh_alive = {r[0] for r in _rows(conn, "MATCH (c:Character) WHERE c.id IN $ids AND "
                                          "coalesce(c.is_dead, false) = false RETURN c.id",
                                    {"ids": sorted(hh_truth)})} - {pid}
    check("D2: the household is the head's living household less the head (and the lord)",
          {p["cid"] for p in pv["circle"]["household"]} == hh_alive,
          ({p["cid"] for p in pv["circle"]["household"]}, hh_alive))
    check("D2: every notable is one of the town's notables",
          all(p["cid"] in nb_truth for p in pv["circle"]["notables"]))
    check("D2: no soul twice", len(cids) == len(set(cids)), cids)
    check("D2: neither the head nor the lord is in the circle", head_cid not in cids and pid not in cids)
    check("D2: every soul is alive", set(cids) <= alive, set(cids) - alive)
    check("D2: every soul has a label and a what",
          all(p.get("label") and isinstance(p.get("what"), str) for p in circle), circle[:3])
    check("D2: the circle is not empty on the seat", bool(circle), pv["circle"])

    print("\nD3. an unmet head's name is not shown")
    today_ord, _today = econ.world_date(conn)
    if head_cid:
        hname = _name_of(conn, head_cid)
        _forget(conn, pid, head_cid)
        blob = json.dumps(towns_book.view(conn, pid)) + json.dumps(towns_book.place_view(conn, pid, seat["id"]))
        b0 = next(p for p in towns_book.view(conn, pid)["places"] if p["id"] == seat["id"])
        check("D3: an unmet, unnamed head: name '' in the book", b0["head"]["name"] == "" and not b0["head"]["known"],
              b0["head"])
        check("D3: ...and his name is nowhere in the book or the page", bool(hname) and hname not in blob, hname)
        _meet(conn, pid, head_cid)
        blob = json.dumps(towns_book.view(conn, pid)) + json.dumps(towns_book.place_view(conn, pid, seat["id"]))
        b0 = next(p for p in towns_book.view(conn, pid)["places"] if p["id"] == seat["id"])
        check("D3: a face met but no name told: still no name (the HAS_MET leak)",
              b0["head"]["name"] == "" and hname not in blob, b0["head"])
        name_knowledge.ensure_knows_name(conn, pid, head_cid, "probe", today_ord * 1440)
        b0 = next(p for p in towns_book.view(conn, pid)["places"] if p["id"] == seat["id"])
        check("D3: once his name is told it shows", b0["head"]["name"] == hname and b0["head"]["known"], b0["head"])
    else:
        check("D3: the seat has a head to test", False, seat)
    soul = next((p for p in circle), None)
    if soul:
        sname = _name_of(conn, soul["cid"])
        _forget(conn, pid, soul["cid"])
        _meet(conn, pid, soul["cid"])
        pv3 = towns_book.place_view(conn, pid, seat["id"])
        p3 = next((p for p in _circle_all(pv3) if p["cid"] == soul["cid"]), None)
        check("D3: a soul of the circle met but not named: no name, a stranger's label",
              p3 is not None and p3["name"] == "" and not p3["known"] and p3["label"] != sname
              and sname not in json.dumps(pv3), (p3, sname))
        name_knowledge.ensure_knows_name(conn, pid, soul["cid"], "probe", today_ord * 1440)
        p3 = next((p for p in _circle_all(towns_book.place_view(conn, pid, seat["id"]))
                   if p["cid"] == soul["cid"]), None)
        check("D3: ...named once told", p3 is not None and p3["name"] == sname and p3["label"] == sname, p3)

    print("\nD4. the places")
    sid4 = (town or seat)["id"]
    pv4 = towns_book.place_view(conn, pid, sid4)
    truth = _rows(conn, "MATCH (s:LocationNode {id: $id})-[:CONTAINS]->(b:LocationNode) "
                        "WHERE b.type = 'Structure' RETURN b.id, b.blob, coalesce(b.title, '') ORDER BY b.id",
                  {"id": sid4})
    want = {r[0]: r[2] for r in truth if clergy_gen._blob(r[1]).get("charter_category") != "Residential"}
    got = {b["id"]: b["title"] for b in pv4["places"]}
    print(f"  ({len(got)} buildings; e.g. {[(b['title'] or b['name'], b['kind'], (b['keeper'] or {}).get('label')) for b in pv4['places']][:6]})")
    check("D4: exactly the non-Residential structures, each with its title", got == want,
          (sorted(set(got) ^ set(want))[:6]))
    from db import shop_names
    from db.placeholder_generator import OCCUPATIONS
    kept = next((b for b in pv4["places"] if b.get("keeper")), None)
    if kept is None and pv4["places"] and circle:
        # an unpeopled town (nobody keeps its shops until it is raised): one soul of the circle is
        # made the real keeper of the first building - his role is its trade's title, he stands in it
        b0, soul4 = pv4["places"][0], circle[0]["cid"]
        title0 = OCCUPATIONS.get(b0["kind"], ("Keeper", 1))[0]
        roles0 = (_one(conn, "MATCH (c:Character {id: $i}) RETURN c.roles", {"i": soul4}) or [[]])[0] or []
        conn.execute("MATCH (c:Character {id: $i}) SET c.roles = $r", {"i": soul4, "r": list(roles0) + [title0]})
        clergy_gen._locate(conn, soul4, b0["id"])
        pv4 = towns_book.place_view(conn, pid, sid4)
        kept = next((b for b in pv4["places"] if b.get("keeper")), None)
        print(f"  (no keeper on this world: {soul4} made the {title0} of {b0['id']} for the check)")
    # D4b. THE KEEPERS ARE READ IN A BATCH (review 11-12 PERF: ~400 reads a city page) and are the same
    # keepers shop_names._living_keeper finds one building at a time; a handful of reads, not a pair
    # per building.
    kinds4 = {b["id"]: b["kind"] for b in pv4["places"]}
    ref4 = {}
    for bid4, kind4 in kinds4.items():
        k = shop_names._living_keeper(conn, bid4, kind4)
        if k and k.get("cid"):
            ref4[bid4] = k["cid"]
    n_q = [0]

    class _Count:
        def __init__(self, c):
            self._c = c

        def execute(self, *a, **k):
            n_q[0] += 1
            return self._c.execute(*a, **k)

        def __getattr__(self, name):
            return getattr(self._c, name)
    try:
        got4 = towns_book._keepers_of(_Count(conn), sid4, kinds4)
    except Exception as exc:
        got4 = f"raised {exc}"
    check("D4b: the batch finds the very keepers the one-by-one read finds", got4 == ref4, (got4, ref4))
    check("D4b: ...and the batch has a keeper to find on this page", bool(ref4), ref4)
    check(f"D4b: ...in {n_q[0]} reads for {len(kinds4)} buildings (3 fixed-hop reads, not a pair each)",
          n_q[0] <= 3 and len(kinds4) > 3, n_q[0])
    _d4_keeper(conn, pid, sid4, kept, today_ord)
    _d5_to_d9(conn, pid, county, book, seat, town, village, circle, today_ord)


def _d4_keeper(conn, pid, sid4, kept, today_ord):
    if kept:
        kc = kept["keeper"]["cid"]
        kname = _name_of(conn, kc)
        _forget(conn, pid, kc)
        pv4 = towns_book.place_view(conn, pid, sid4)
        k4 = next(b for b in pv4["places"] if b["id"] == kept["id"])["keeper"]
        page = json.dumps(pv4)
        title_has = kname and any(kname in (b.get("title") or "") for b in pv4["places"])
        check("D4: a keeper the lord does not know: name '' and not known", k4["name"] == "" and not k4["known"], k4)
        check("D4: ...and his name is nowhere in the page (but a painted sign)",
              not kname or title_has or kname not in page, kname)
        name_knowledge.ensure_knows_name(conn, pid, kc, "probe", today_ord * 1440)
        k4 = next(b for b in towns_book.place_view(conn, pid, sid4)["places"] if b["id"] == kept["id"])["keeper"]
        check("D4: once known, the keeper is named", k4["name"] == kname and k4["known"], k4)
    else:
        check("D4: some building has a keeper", False, "no building and no circle to keep one")


def _d5_to_d9(conn, pid, county, book, seat, town, village, circle, today_ord):
    print("\nD5. the matters")
    from db import matters as mt
    real = mt._member_docket
    try:
        t0 = time.perf_counter()
        pv5 = towns_book.place_view(conn, pid, seat["id"])
        print(f"  (the real docket: {len(pv5['matters'])} of the seat's; {(time.perf_counter() - t0) * 1000:.0f} ms)")
        check("D5: the real docket reads", isinstance(pv5["matters"], list))
        # the heavy military adapter (lawful_causes) never runs for a town's page (review 11-12 PERF)
        seen_skips, real_build = [], mt.build

        def _spy(c, pid_=None, write=False, skip=(), light=False):
            seen_skips.append(tuple(skip))
            return real_build(c, pid_, write=write, skip=skip, light=light)
        mt.build = _spy
        mt._MEMBERS["key"] = None
        mt._DOCKET["key"] = None
        try:
            towns_book.place_view(conn, pid, seat["id"])
        finally:
            mt.build = real_build
        check("D5: a town page builds no military docket", bool(seen_skips)
              and all("military" in sk for sk in seen_skips), seen_skips)
        here = next((p for p in circle if p.get("cid")), None)
        away = _one(conn, "MATCH (c:Character)-[:LOCATED_IN]->(f:LocationNode {type: 'Fortification'}) "
                          "WHERE coalesce(c.is_dead, false) = false RETURN c.id ORDER BY c.id LIMIT 1")
        home_here = here and post_engine.place_of_char(conn, here["cid"]) == seat["id"]
        other_sid = next((p["id"] for p in book["places"] if p["id"] != seat["id"]), "elsewhere_d5")
        fake = [
            {"id": "m_here", "kind": "reeve_choice", "source": "choosing", "line": "A choosing here",
             "ref": {"sid": seat["id"]}, "due_day": today_ord + 5},
            {"id": "m_there", "kind": "reeve_choice", "source": "choosing", "line": "A choosing there",
             "ref": {"sid": other_sid}},
            {"id": "m_pet_here", "kind": "petition", "source": "petition", "line": "Her petition",
             "ref": {"cid": here["cid"] if here else ""}},
            {"id": "m_pet_away", "kind": "petition", "source": "petition", "line": "His petition",
             "ref": {"cid": away[0] if away else ""}},
        ]
        mt._member_docket = lambda _c, _p=None, fresh=False: list(fake)
        ids = [m["id"] for m in towns_book.place_view(conn, pid, seat["id"])["matters"]]
        want5 = ["m_here"] + (["m_pet_here"] if home_here else [])
        check("D5: exactly the matters that belong here", ids == want5, (ids, want5))
        m0 = next((m for m in towns_book.place_view(conn, pid, seat["id"])["matters"]), {})
        check("D5: a matter carries its id, line and due date",
              m0.get("id") == "m_here" and m0.get("line") == "A choosing here" and bool(m0.get("due_s")), m0)
    finally:
        mt._member_docket = real

    print("\nD6. the works by the place's kind")
    fort = fw._seat_fort_of(conn, county)
    tpage = towns_book.place_view(conn, pid, (town or seat)["id"])["works"]
    vworks = (towns_book.place_view(conn, pid, village["id"])["works"] if village
              else towns_book._works(conn, pid, county, "Village"))
    print(f"  (fort {fort}; town offers {[o['key'] for o in tpage['offers']]}; barred {tpage['barred']}; "
          f"village offers {[o['key'] for o in vworks['offers']]}; title {tpage['title_id']})")
    tkeys = {o["key"] for o in tpage["offers"]} | {b["key"] for b in tpage["built"]}
    vkeys = {o["key"] for o in vworks["offers"]} | {b["key"] for b in vworks["built"]}
    # P5 fix H5: a work that stands IN a place shows on that place's page whatever its kind (a village's
    # mill, a vineyard in town); every other one on the page of its kind
    t_id, v_id = (town or seat)["id"], (village or {}).get("id")
    t_odd = {e["key"] for e in tpage["offers"] + tpage["built"]
             if e["key"] not in towns_book.TOWN_WORKS and e.get("place_id") != t_id}
    v_odd = {e["key"] for e in vworks["offers"] + vworks["built"]
             if e["key"] not in towns_book.VILLAGE_WORKS and (not v_id or e.get("place_id") != v_id)}
    check("D6: a town page shows only town works, or works standing in that town", not t_odd, t_odd)
    check("D6: a village page offers no castle work", not (vkeys & towns_book.CASTLE_WORKS), vkeys)
    check("D6: ...nor a town's, unless it stands in that village", not v_odd, v_odd)
    check("D6: a town page offers no castle work", not (tkeys & towns_book.CASTLE_WORKS), tkeys)
    check("D6: each offer's cost is the catalogue's",
          all(o["cost_d"] == fw.WORKS[o["key"]]["cost_d"] and o["first_d"] == fw.WORKS[o["key"]]["inst_d"]
              for o in tpage["offers"] + vworks["offers"]))
    check("D6: the page orders under a seal of the lord's", bool(tpage["title_id"]), tpage)

    print("\nD7. one work at a time per county")
    blob = fw._county_blob(conn, county)
    saved = json.dumps(blob)
    try:
        works = fw.works_of(blob)
        works["active"] = {"key": "walls", "paid_half": 100, "weeks_done": 3, "stalled": 0,
                           "started_day": today_ord - 21, "months": 4, "inst_d": 1950, "weeks": 16,
                           "inst_n": 1, "inst_month": "", "materials": {}, "got": {}}
        fw._save_works(conn, county, works)
        w7 = towns_book.place_view(conn, pid, (town or seat)["id"])["works"]
        check("D7: a castle work in hand: no progress on the town page",
              w7["active"] is None and (w7["elsewhere"] or {}).get("name") == "walls", w7)
        check("D7: ...and every offer is closed by it",
              all(not o["ok"] and o["reason"] == "already_active" for o in w7["offers"]), w7["offers"])
        check("D7: ...yet the same works are offered as when the builders were free (the land's refusals "
              "stay counted, not offered)",
              sorted(o["key"] for o in w7["offers"]) == sorted(o["key"] for o in tpage["offers"])
              and w7["barred"] == tpage["barred"],
              (sorted(o["key"] for o in w7["offers"]), sorted(o["key"] for o in tpage["offers"])))
        works["active"] = dict(works["active"], key="muster_yard", weeks=7, weeks_done=2)
        fw._save_works(conn, county, works)
        w7 = towns_book.place_view(conn, pid, (town or seat)["id"])["works"]
        check("D7: a town work in hand shows here with its weeks",
              (w7["active"] or {}).get("key") == "muster_yard" and w7["active"]["weeks_done"] == 2
              and w7["active"]["weeks"] == 7 and w7["elsewhere"] is None, w7)
    finally:
        conn.execute("MATCH (l:LocationNode {id: $id}) SET l.blob = $b", {"id": county, "b": saved})

    print("\nD8. ordering from the book is the real call")
    w8 = towns_book.place_view(conn, pid, (town or seat)["id"])["works"]
    pick = next((o for o in w8["offers"] if o["ok"]), None)
    if pick is None:
        # coin is the only thing between him and a work (the land's refusals are not offered):
        # fill the county's title on this copy so one can begin
        coined = next((o for o in w8["offers"] if o["reason"] == "short_coin"), None)
        if coined and w8["title_id"]:
            conn.execute("MATCH (t:TitleNode {id: $t}) SET t.gold = $g",
                         {"t": w8["title_id"], "g": coined["first_d"] * 3})
            w8 = towns_book.place_view(conn, pid, (town or seat)["id"])["works"]
            pick = next((o for o in w8["offers"] if o["ok"]), None)
    if pick:
        res = fw.start_work(conn, pid, w8["title_id"], w8["county_id"], pick["key"])
        check("D8: start_work with the page's title, county and key opens the work", res.get("ok"), res)
        w8b = towns_book.place_view(conn, pid, (town or seat)["id"])["works"]
        check("D8: the page then shows it in hand, its first instalment paid",
              (w8b["active"] or {}).get("key") == pick["key"]
              and int(w8b["active"]["paid_d"]) == pick["first_d"], (w8b["active"], pick))
        check("D8: and offers nothing more while it stands",
              all(not o["ok"] for o in w8b["offers"]), w8b["offers"])
    else:
        print(f"  (no town work can begin on this world: {[(o['key'], o['reason']) for o in w8['offers']]})")
        check("D8: some town work can begin with coin", False, w8)

    print("\nD9. every work is placed")
    # fe671354 added `toll_house` (its site a crossing's token); batch-1129b WP-TOLL put it in
    # TOWN_WORKS (user 11-29: on the page of the town at its crossing), so the probe-local
    # crossing set is gone: every work is still in exactly one of the book's own three sets
    placed = [towns_book.TOWN_WORKS, towns_book.VILLAGE_WORKS, towns_book.CASTLE_WORKS]
    stray = [k for k in fw.WORKS if sum(k in s for s in placed) != 1]
    check("D9: every catalogue work is a town's, a village's or a castle's, exactly one", not stray, stray)
    # WP-TOLL: the toll house is offered only on the page of a place at the crossing's own road end, each
    # crossing on one page at most, and always one the work could really be built at (crossings.toll_sites)
    # (the seat county may hold no untolled crossing: then the first county that does, read by _works itself)
    from db import crossings
    xc, real = county, {c["token"] for c in crossings.toll_sites(conn, county)[0]}
    for (c9,) in ([] if real else _rows(conn, "MATCH (c:LocationNode) WHERE c.type = 'County' RETURN c.id "
                                             "ORDER BY c.id")):
        real = {c["token"] for c in crossings.toll_sites(conn, c9)[0]}
        if real:
            xc = c9
            break
    pages = {}
    xc_places = [r_ for r_ in _rows(conn, "MATCH (co:LocationNode {id: $id})-[:CONTAINS]->(s:LocationNode) "
                                          "WHERE s.type IN ['Settlement', 'Village'] RETURN s.id, s.type",
                                    {"id": xc})]
    xc_ids = {r_[0] for r_ in xc_places}

    def _at_end(t, page):
        # a road end of the crossing; or, where neither end is a town or village of the county (a
        # castle's road to the next county - review 11-29), the county's place nearest the crossing
        ends = str(t)[5:].split("|")[:2]
        return page in ends if any(e in xc_ids for e in ends) else page in xc_ids
    for psid, pty in xc_places:
        w9 = towns_book._works(conn, pid, xc, "Village" if pty == "Village" else "Town", sid=psid)
        for o in w9["offers"]:
            if o["key"] == "toll_house":
                pages.setdefault(o["place_id"], []).append(psid)
    print(f"  (toll house offers in {xc}: {len(pages)} of {len(real)} untolled crossings, on "
          f"{len({p for ps in pages.values() for p in ps})} page(s))")
    if real:
        check("D9: a county with an untolled crossing offers a toll house on some page", bool(pages), real)
    check("D9: a toll house offered only at a real untolled crossing, on one page, a place at its road end",
          all(t in real and len(ps) == 1 and _at_end(t, ps[0]) for t, ps in pages.items()),
          pages)
    check("D9: no placed key that the catalogue lacks",
          all(k in fw.WORKS for s in placed for k in s), [k for s in placed for k in s if k not in fw.WORKS])


def main():
    print("=== towns drill probe ===")
    if not os.environ.get("SOVEREIGN_PROBE_WORK_DIR") or not os.environ.get("SOVEREIGN_WORLD_DIR"):
        print("REFUSED: run through backend/db/run_probes.py (it hands this probe a world copy)")
        sys.exit(2)
    db = kuzu.Database(world_paths.db_file())
    conn = kuzu.Connection(db)
    try:
        run_probe(conn)
    finally:
        del conn
        db.close()
    print(f"\n=== {PASS} passed, {FAIL} failed ===")
    sys.exit(0 if FAIL == 0 else 1)


if __name__ == "__main__":
    main()
