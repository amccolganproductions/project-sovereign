"""
visit_matters_probe.py - the lord and the visit (visits & letters epic, phase 3a).

Offline, on a COPY of the world (no server, no model; the NPC's answer is the
keyed rule, the reply letter's words are never asked for):
    backend\\.venv\\Scripts\\python.exe backend\\db\\run_probes.py --probe visit_matters_probe

  A  /api/visits/options: earliest day, purposes (homage only to his liege), the stay range
  B  the lord INVITES: a letter minted from him carrying the visit, a bad day refused with a
     reason, a dark room leaves no visit behind; delivery -> the NPC answers by the rule
     (yes: agreed; no: declined; another time: the visit moves, the lord owes the next word);
     the reply letter is told the decision as data and, once read, shows him the answer;
     an agreed visit rides on its day
  C  the "another time" round trip through the Matters door: the counter is HELD out of the
     docket until its reply letter is read, answered by letter (receive / another day), lands
     on delivery
  D  the lord ASKS to come (he is the guest): agreed -> no train; in the host's fort on the
     day -> staying; leaving early is noted; never coming -> lapsed, the host's regard -3
  E  an NPC proposes (kin/friend): a REAL letter to the lord, the card held until the letter
     is read, one a week, receive by letter -> agreed on delivery; a proposal never read lapses
     with no regard lost, a read one let lapse costs -2
  F  an incoming Invite (the lord is the guest): will_come / decline / another day, face to face
  H  the rule unforced: a clash is another time (the next free window), the die is keyed
  G  rank duty and the season weigh on the NPC's willingness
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


def main_():
    import main as m
    import post_api
    import visits_api
    from post_api import SendRequest
    from db import (bearer, drama_engine as de, guests, lieges, matter_post,
                    matters, name_knowledge, noble_travel, visits, war_engine,
                    word)
    from db import post_engine as pe

    conn = m.conn
    pid = matters.player_id(conn)
    if not pid:
        check("0.1 a lord", False)
        return _end()
    post_api._too_dark = lambda _pid: False
    try:
        import line_editor
        line_editor.edit_if_needed = lambda *a, **k: {"changed": False, "line": ""}
    except Exception:
        pass
    visits.PROPOSE_P_WEEK = 0.0            # the natural weekly lane stays quiet; force=True is the probe's
    guests._ensure_noble_travel(conn)
    war_engine.ensure_schema(conn)
    visits.ensure_schema(conn)
    locs = m.character_locations
    host_fort = visits.host_fort_of(conn, pid)
    check("0.1 the lord's keep resolves", bool(host_fort), str(host_fort))

    def set_day(d, minute=480):
        conn.execute("MATCH (g:GameState) SET g.current_date = $d, g.current_time = $t",
                     {"d": datetime.date.fromordinal(int(d)), "t": int(minute)})
        try:
            matters.bump_epoch()
        except Exception:
            pass

    def today():
        return visits._today(conn)

    # ---- the cast: landed rulers elsewhere, a road to ride, free
    t0 = today()
    cand = []
    for cid, in rows(conn, "MATCH (c:Character)-[:HOLDS_TITLE]->(t:TitleNode) "
                           "WHERE c.id <> $p AND coalesce(c.is_dead, false) = false "
                           "AND t.tier IN ['Count', 'Duke', 'King'] "
                           "RETURN DISTINCT c.id ORDER BY c.id", {"p": pid}):
        f = guests._fort_of_char(conn, cid)
        if not f or guests._normalize_fort(conn, f) == host_fort:
            continue
        if guests._is_captive(conn, cid) or guests._in_field(conn, cid) \
                or guests._at_war_with(conn, pid, cid):
            continue
        if guests._at_war_with(conn, cid, pid) or guests.road_days(conn, cid, host_fort) < 1:
            continue
        if not pe.place_of_char(conn, cid):
            continue
        cand.append(cid)
    check("0.2 at least nine rulers to write to", len(cand) >= 9, str(len(cand)))
    if len(cand) < 9:
        return _end()
    R1, R2, R3, R4, R5, K1, K2, K3, R6 = cand[:9]
    now_min = lambda: today() * 1440 + 600
    for c in cand[:9]:
        name_knowledge.ensure_knows_name(conn, pid, c, "told", now_min())
    home_room = locs.get(pid)
    if not home_room:
        r = rows(conn, "MATCH (c:Character {id: $p})-[:LOCATED_IN]->(l:LocationNode) RETURN l.id "
                       "ORDER BY l.id LIMIT 1", {"p": pid})
        home_room = r[0][0] if r else ""
    # the lord is nowhere near any of them (no face to face by accident)
    for c in cand[:9]:
        if locs.get(c) == home_room:
            locs.pop(c, None)

    class Dice:
        """Force the NPC's answer: willingness p, the keyed die h."""
        def __init__(self, p, h=0.5):
            self.p, self.h = p, h

        def __enter__(self):
            self._w, self._h = visits._willingness, visits._h01
            visits._willingness = lambda c, v, a: (self.p, [])
            visits._h01 = lambda k: self.h

        def __exit__(self, *a):
            visits._willingness, visits._h01 = self._w, self._h

    def deliver(lid, minute=None):
        letter = pe.load_letter(conn, lid)
        pe._deliver_hand(conn, letter, minute or now_min(), [], to_player=False)
        return pe.load_letter(conn, lid)

    def reply_to(lid):
        """What the reply lane ends in: create_reply (the words are the model's)."""
        orig = pe.load_letter(conn, lid)
        rid = pe.create_reply(conn, orig, "(a reply, written elsewhere)")
        return pe.load_letter(conn, rid) if rid else None

    def lord_reads(letter):
        """post_api.read_letter's side effects on a letter from the other end."""
        pe.set_state(conn, letter, "read", read_minute=now_min())
        bearer.release_letter(conn, letter["id"])
        visits.on_letter_read(conn, pe.load_letter(conn, letter["id"]), pid, now_min())

    def docket_ids():
        return {x["id"] for x in matters.docket(conn, pid)}

    def raw_card(mid):
        return next((x for x in matters.build(conn, pid, write=False)[0] if x["id"] == mid), None)

    def mine_of(vid):
        return next((x for x in visits.mine(conn, pid) if x["id"] == vid), None)

    def op(a, b):
        return visits._opinion(conn, a, b)

    # ================================================================ A
    print("\n--- A: options ---")
    o = visits_api.visits_options(R1)
    inv, ask = o["modes"]["invite"], o["modes"]["ask"]
    check("A.1 both ways are offered with an earliest day beyond today",
          inv["ok"] and ask["ok"] and inv["earliest_arrive_day"] > today()
          and ask["earliest_arrive_day"] > inv["earliest_arrive_day"] - 1,
          str((inv, ask))[:300])
    check("A.2 the earliest day comes with a date for the composer",
          bool(inv["earliest_arrive_iso"]) and o["stay"]["min"] >= 1 and o["stay"]["max"] > o["stay"]["default"])
    check("A.3 friendship fits anyone", any(p["id"] == "friendship" for p in inv["purposes"]))
    liege = lieges.liege_of(conn, pid)
    homage_ok = [c for c in cand[:9]
                 if any(p["id"] == "homage" for p in visits.options(conn, pid, c)["modes"]["ask"]["purposes"])]
    check("A.4 homage is offered, when asking, to his liege alone",
          all(c == liege for c in homage_ok), f"liege={liege} offered={homage_ok}")
    if liege:
        lo = visits.options(conn, pid, liege)
        check("A.5 his liege may be asked for homage", any(p["id"] == "homage" for p in lo["modes"]["ask"]["purposes"])
              or not lo["modes"]["ask"]["ok"], str(lo["modes"]["ask"])[:200])
    else:
        print("note: the lord has no liege in this world; A.5 not exercised")
    check("A.6 'kin' is for kin only", not any(p["id"] == "kin" for p in inv["purposes"])
          or R1 in visits._kin(conn, pid))
    check("A.7 a soul under his own roof cannot be visited",
          not visits.options(conn, pid, pid)["modes"]["ask"]["ok"])

    # ================================================================ B
    print("\n--- B: the lord invites ---")
    arr1 = inv["earliest_arrive_day"] + 3
    t_before = today()
    live_before = len(visits.live_for(conn, pid))
    bad = visits_api.visits_invite(visits_api.ProposalRequest(
        cid=R1, arrive_day=t_before, stay_days=3, purpose="friendship"))
    check("B.1 a day the road does not allow is refused, with a reason",
          bad["ok"] is False and bad["code"] in ("too_far", "too_soon") and bool(bad["reason"]), str(bad))
    bad2 = visits_api.visits_invite(visits_api.ProposalRequest(
        cid=R1, arrive_day=arr1, stay_days=3, purpose="homage"))
    check("B.2 a purpose that does not fit is refused", bad2["ok"] is False
          and bad2["code"] == "purpose_not_fitting", str(bad2))
    post_api._too_dark = lambda _pid: True
    dark = visits_api.visits_invite(visits_api.ProposalRequest(
        cid=R1, arrive_day=arr1, stay_days=3, purpose="friendship"))
    post_api._too_dark = lambda _pid: False
    check("B.3 a letter that would not seal leaves no visit standing",
          dark["ok"] is False and dark["code"] == "send_failed"
          and len(visits.live_for(conn, pid)) == live_before, str(dark))

    r1 = visits_api.visits_invite(visits_api.ProposalRequest(
        cid=R1, arrive_day=arr1, stay_days=3, purpose="friendship", body="Come and see my hall."))
    check("B.4 the invitation went", r1.get("ok") is True and r1.get("visit_id") and r1.get("letter_id"), str(r1))
    vid1, lid1 = r1["visit_id"], r1["letter_id"]
    v1 = visits.get(conn, vid1)
    l1 = pe.load_letter(conn, lid1)
    check("B.5 a visit 'proposed' by the lord as host, R1 the guest",
          v1["state"] == "proposed" and v1["proposer"] == "host" and v1["guest"] == R1 and v1["host"] == pid)
    check("B.6 the letter is his, to R1, carries the visit and his own words",
          l1["sender_cid"] == pid and l1["recipient_cid"] == R1 and l1.get("visit_id") == vid1
          and l1["body"] == "Come and see my hall.", str(l1)[:300])
    m1 = mine_of(vid1)
    check("B.7 he sees it as awaiting their answer", m1 and m1["awaiting"] == "their_answer"
          and m1["proposer"] == "me" and m1["state"] == "proposed", str(m1))
    ov = visits_api.visits_invite(visits_api.ProposalRequest(
        cid=R1, arrive_day=arr1 + 1, stay_days=3, purpose="friendship"))
    check("B.8 a second proposal on the same days is 'already promised'",
          ov["ok"] is False and ov["code"] == "overlap", str(ov))

    with Dice(0.9):
        l1 = deliver(lid1)
    v1 = visits.get(conn, vid1)
    check("B.10 on delivery R1 answers by the rule: agreed", v1["state"] == "agreed"
          and (v1.get("last") or {}).get("answer") == "yes" and v1["answers"].get(R1) == "yes", str(v1))
    check("B.11 the reply is owed (his letter lies unanswered in R1's hand)",
          R1 in pe.souls_with_unanswered_mail(conn))
    snap = pe._reply_snapshot(conn, l1)
    check("B.12 the reply is told the decision as data lines",
          any("agreed" in x for x in snap["visit"]) and any("Visit:" in x for x in snap["visit"]), str(snap["visit"]))
    m1 = mine_of(vid1)
    check("B.13 the answer is not yet in his hands: still awaiting", m1 and m1["state"] == "proposed"
          and m1["awaiting"] == "their_answer", str(m1))
    rep1 = reply_to(lid1)
    check("B.14 the reply letter carries the visit", bool(rep1) and rep1.get("visit_id") == vid1)
    lord_reads(rep1)
    m1 = mine_of(vid1)
    check("B.15 reading it shows him: agreed", m1 and m1["state"] == "agreed" and m1["awaiting"] == "", str(m1))

    # the road: she rides in on the day
    rd1 = int(v1.get("road") or 0)
    set_day(arr1 - rd1 - 1)
    visits.daily_step(conn, arr1 - rd1 - 1)
    check("B.16 the day before she must set out she is still at home",
          visits.get(conn, vid1)["state"] == "agreed")
    set_day(arr1 - rd1)
    visits.daily_step(conn, arr1 - rd1)
    check("B.17 on the day she must set out she is on the road", visits.get(conn, vid1)["state"] == "riding")
    j = next((x for x in __import__("tick_engine")._load_journeys() if x.get("visit_id") == vid1), None)
    legs = max(1, len((j or {}).get("itinerary") or []))
    d_in = arr1 - rd1 + legs + visits.ARRIVE_GRACE_DAYS
    set_day(d_in)
    visits.daily_step(conn, d_in)
    check("B.18 and she is staying under his roof", visits.get(conn, vid1)["state"] == "staying",
          visits.get(conn, vid1)["state"])
    # end that stay cleanly (a farewell is a later phase's): the evening bell
    dep1 = visits.get(conn, vid1)["depart_day"]
    set_day(dep1)
    visits.daily_step(conn, dep1)
    visits.tick(conn, dep1 * 1440 + visits.LEAVE_HOUR_MIN)
    check("B.19 she rides home at the evening bell", visits.get(conn, vid1)["state"] == "done")
    jr = next((x for x in __import__("tick_engine")._load_journeys() if x.get("visit_id") == vid1), None)
    if jr is not None:
        noble_travel.on_return_arrival(conn, jr, [])
        noble_travel._drop_visit_journey(vid1)

    # --- declined
    base = today() + 1
    o2 = visits.options(conn, pid, R2)["modes"]["invite"]
    arr2 = o2["earliest_arrive_day"] + 4
    r2 = visits_api.visits_invite(visits_api.ProposalRequest(cid=R2, arrive_day=arr2, stay_days=2,
                                                             purpose="friendship", body="Visit me."))
    check("B.20 a second invitation went", r2.get("ok") is True, str(r2))
    vid2 = r2["visit_id"]
    with Dice(0.1):
        deliver(r2["letter_id"])
    v2 = visits.get(conn, vid2)
    check("B.21 R2 declines: the visit is declined", v2["state"] == "declined"
          and (v2.get("last") or {}).get("answer") == "no", str(v2))
    snap2 = pe._reply_snapshot(conn, pe.load_letter(conn, r2["letter_id"]))
    check("B.22 the reply is told he declined", any("declined" in x for x in snap2["visit"]), str(snap2["visit"]))
    rep2 = reply_to(r2["letter_id"])
    lord_reads(rep2)
    check("B.23 a declined visit is not on his list", mine_of(vid2) is None)
    check("B.24 R2 may be asked again (the declined visit blocks nothing)",
          visits.check_proposal(conn, R2, pid, pid, arr2 + 20, 2, "friendship")[0])

    # ================================================================ C
    print("\n--- C: another time, through the Matters door ---")
    o3 = visits.options(conn, pid, R3)["modes"]["invite"]
    arr3 = o3["earliest_arrive_day"] + 5
    r3 = visits_api.visits_invite(visits_api.ProposalRequest(cid=R3, arrive_day=arr3, stay_days=3,
                                                             purpose="friendship", body="Come."))
    vid3, lid3 = r3["visit_id"], r3["letter_id"]
    mid3 = visits.matter_id(vid3)
    with Dice(0.4):
        deliver(lid3)
    v3 = visits.get(conn, vid3)
    check("C.1 R3 cannot then: the visit moved to a later day and the lord owes the next word",
          v3["state"] == "proposed" and v3["arrive_day"] > arr3 and v3["proposer"] == "guest"
          and v3["round"] == 1, str(v3))
    check("C.2 the card is held out of his docket (he has not been told yet)",
          bearer.is_held(conn, mid3) and mid3 not in docket_ids())
    check("C.3 he cannot see it on his visits either", mine_of(vid3) is None)
    for _ in range(2):
        matters.bump_epoch()
        matters.refresh_holds(conn, pid)        # the pulse's sweep must not let the hold go
    check("C.3b the pulse's sweep leaves the held counter held", bearer.is_held(conn, mid3)
          and mid3 not in docket_ids())
    card = raw_card(mid3)
    check("C.4 the matter exists, an incoming Visit with its three verbs",
          bool(card) and card["kind"] == "visit_proposal"
          and [v["id"] for v in card["verbs"] if v["id"] in matters.VISIT_VERBS]
          == ["receive", "another_time", "not_now"], str(card and [v["id"] for v in card["verbs"]]))
    check("C.5 the card is data: who, the day, the stay",
          card["ref"]["arrive_day"] == v3["arrive_day"] and card["ref"]["stay_days"] == 3
          and card["ref"]["purpose"] == "friendship" and card["about"] == [R3])
    rep3 = reply_to(lid3)
    h = bearer._load(conn)["holds"].get(mid3) or {}
    check("C.6 the reply letter carries the counter: the hold now stands on it",
          h.get("letter") == rep3["id"] and mid3 in (pe.load_letter(conn, rep3["id"]).get("matter_ids") or []), str(h))
    lord_reads(pe.load_letter(conn, rep3["id"]))
    check("C.7 read, the card joins his docket", mid3 in docket_ids())
    m3 = mine_of(vid3)
    check("C.8 and the visit shows him: his answer is owed", m3 and m3["awaiting"] == "my_answer", str(m3))
    lm = matter_post.matters_on_letter(conn, pid, pe.load_letter(conn, rep3["id"]))
    check("C.9 the letter's own view offers the visit's verbs, answered by letter to R3",
          len(lm) == 1 and (lm[0].get("letter_to") or {}).get("cid") == R3
          and any(v["id"] == "receive" for v in lm[0]["verbs"]), str(lm)[:300])
    g = matters.act(conn, None, mid3, "receive", {}, by_letter=True)
    check("C.10 from the book the answer goes by letter, prefilled in his own voice",
          g.get("reason") == "by_letter" and (g.get("letter_to") or {}).get("cid") == R3
          and g.get("prefill") == "I will receive you.", str(g))
    set_before = visits.get(conn, vid3)["arrive_day"]
    sealed = post_api.send_letter(SendRequest(recipient_cid=R3, body="",
                                              matters=[{"matter_id": mid3, "verb": "receive"}]))
    check("C.11 sealed in a letter: on the road, nothing yet changed",
          bool(sealed.get("letter_id")) and visits.get(conn, vid3)["state"] == "proposed"
          and bool((raw_card(mid3) or {}).get("on_road")))
    deliver(sealed["letter_id"])
    v3 = visits.get(conn, vid3)
    check("C.12 on delivery the counter is accepted: agreed on the new day",
          v3["state"] == "agreed" and v3["arrive_day"] == set_before, str(v3))
    snap3 = pe._reply_snapshot(conn, pe.load_letter(conn, sealed["letter_id"]))
    check("C.13 the reply to it is told the lord agreed",
          any("agreed" in x and "the lord" in x for x in snap3["visit"]), str(snap3["visit"]))
    visits.cancel(conn, vid3)

    # another day of his own naming
    o3b = visits.options(conn, pid, R3)["modes"]["invite"]
    arr3b = o3b["earliest_arrive_day"] + 5
    r3b = visits_api.visits_invite(visits_api.ProposalRequest(cid=R3, arrive_day=arr3b, stay_days=3,
                                                              purpose="friendship", body="Come."))
    vid3b, mid3b = r3b["visit_id"], visits.matter_id(r3b["visit_id"])
    with Dice(0.4):
        deliver(r3b["letter_id"])
    rep3b = reply_to(r3b["letter_id"])
    lord_reads(pe.load_letter(conn, rep3b["id"]))
    counter_day = visits.get(conn, vid3b)["arrive_day"]
    mine_day = counter_day + 9
    sealed_b = post_api.send_letter(SendRequest(
        recipient_cid=R3, body="Rather then.",
        matters=[{"matter_id": mid3b, "verb": "another_time", "args": {"arrive_day": mine_day}}]))
    check("C.14 another day sealed in a letter", bool(sealed_b.get("letter_id")), str(sealed_b))
    with Dice(0.9):
        deliver(sealed_b["letter_id"])
    v3b = visits.get(conn, vid3b)
    check("C.15 on delivery R3 answers the new day again: agreed on the lord's day",
          v3b["state"] == "agreed" and v3b["arrive_day"] == mine_day and v3b["round"] == 2, str(v3b))
    visits.cancel(conn, vid3b)

    # ================================================================ D
    print("\n--- D: the lord asks to come ---")
    set_day(today() + 1)
    o4 = visits.options(conn, pid, R4)["modes"]["ask"]
    arr4 = o4["earliest_arrive_day"] + 4
    r4 = visits_api.visits_ask(visits_api.ProposalRequest(cid=R4, arrive_day=arr4, stay_days=6,
                                                          purpose="friendship", body="May I come?"))
    check("D.1 the asking went", r4.get("ok") is True, str(r4))
    vid4 = r4["visit_id"]
    v4 = visits.get(conn, vid4)
    check("D.2 a visit with the lord as guest, proposed by him",
          v4["guest"] == pid and v4["host"] == R4 and v4["proposer"] == "guest")
    with Dice(0.9):
        deliver(r4["letter_id"])
    v4 = visits.get(conn, vid4)
    check("D.3 R4 receives him: agreed", v4["state"] == "agreed", str(v4))
    set_day(arr4 - 3)
    visits.daily_step(conn, arr4 - 3)
    check("D.4 no train is built for the lord: still agreed, no journey",
          visits.get(conn, vid4)["state"] == "agreed"
          and not any(x.get("visit_id") == vid4 for x in __import__("tick_engine")._load_journeys()))
    f4 = v4["host_fort"]
    # most keeps of a fresh world have no rooms built yet (they are lazy): the lord
    # stands at the keep's own node, which word.place_of resolves to itself
    room4 = f4
    check("D.5 the host's keep is a place the lord can stand", bool(room4) and bool(word.place_of(conn, room4)), f4)

    def put_lord(room):
        locs[pid] = room
        if room:
            conn.execute("MATCH (c:Character {id: $p})-[r:LOCATED_IN]->(:LocationNode) DELETE r", {"p": pid})
            conn.execute("MATCH (c:Character {id: $p}), (l:LocationNode {id: $l}) "
                         "CREATE (c)-[:LOCATED_IN]->(l)", {"p": pid, "l": room})

    set_day(arr4 - 2)
    visits.daily_step(conn, arr4 - 2)
    check("D.6 two days before, away from the keep, he is still only expected",
          visits.get(conn, vid4)["state"] == "agreed")
    put_lord(room4)
    check("D.7 the lord stands in the host's fort (word.lord_place)",
          guests._normalize_fort(conn, word.lord_place(conn, pid) or "") == f4,
          str(word.lord_place(conn, pid)))
    set_day(arr4)
    visits.daily_step(conn, arr4)
    v4 = visits.get(conn, vid4)
    check("D.8 in the host's fort on the day: staying, the stay counted from the day",
          v4["state"] == "staying" and v4["depart_day"] == arr4 + 6, str(v4))
    check("D.9 the arrival is in the ledger", visits.facts_of(conn, vid4).get("arrived_day") == arr4)
    put_lord(home_room)
    set_day(arr4 + 2)
    visits.daily_step(conn, arr4 + 2)
    v4e = visits.get(conn, vid4)
    check("D.10 leaving before the day before his departure ENDS the stay (11-05 fix): done, the host's "
          "verdict of him counts left_early against him",
          v4e["state"] == "done" and (v4e.get("verdict") or {}).get("v") in ("disappointed", "insulted"),
          str(v4e))
    check("D.11 ...and it stays ended (nothing raises it again)", visits.get(conn, vid4)["state"] == "done")
    set_day(arr4 + 6)
    visits.daily_step(conn, arr4 + 6)
    visits.tick(conn, (arr4 + 6) * 1440 + visits.LEAVE_HOUR_MIN)
    check("D.12 at his day the stay ends (done)", visits.get(conn, vid4)["state"] == "done")

    # --- never comes
    set_day(today() + 1)
    o5 = visits.options(conn, pid, R5)["modes"]["ask"]
    arr5 = o5["earliest_arrive_day"] + 4
    r5 = visits_api.visits_ask(visits_api.ProposalRequest(cid=R5, arrive_day=arr5, stay_days=3,
                                                          purpose="friendship", body="May I come?"))
    vid5 = r5["visit_id"]
    with Dice(0.9):
        deliver(r5["letter_id"])
    check("D.13 a second visit agreed", visits.get(conn, vid5)["state"] == "agreed")
    op5 = op(R5, pid)
    set_day(arr5 + 2)
    visits.daily_step(conn, arr5 + 2)
    check("D.14 two days late he may still come", visits.get(conn, vid5)["state"] == "agreed")
    set_day(arr5 + 3)
    visits.daily_step(conn, arr5 + 3)
    v5 = visits.get(conn, vid5)
    check("D.15 never came: lapsed, a no-show", v5["state"] == "lapsed" and v5.get("why") == "no_show", str(v5))
    check("D.16 the host thinks the less of him: -3", op(R5, pid) == op5 + visits.NOSHOW_REGARD,
          f"{op5} -> {op(R5, pid)}")
    mem = rows(conn, "MATCH (c:Character {id: $c})-[:HAS_MEMORY]->(m:MemoryNode) "
                     "WHERE m.subjective_summary CONTAINS 'did not come' RETURN m.id", {"c": R5})
    check("D.17 and he remembers it", len(mem) >= 1)

    # ================================================================ E
    print("\n--- E: the realm writes to the lord ---")
    for k in (K1, K2, K3):
        de._ensure_flag_edge(conn, pid, k, "IS_FRIEND")
        cur = op(k, pid)
        if cur < 55:
            de._bump_edge(conn, k, pid, "OPINION_OF", 55 - cur)
    wk = ((today() // 7) + 2) * 7 + 1
    set_day(wk)
    vE = visits.npc_propose_to_lord(conn, wk, force=True, only=[K1])
    check("E.1 an NPC proposes", bool(vE))
    if vE:
        vE_ = visits.get(conn, vE)
        midE = visits.matter_id(vE)
        check("E.2 a visit proposed by the writer, the lord the host", vE_["state"] == "proposed"
              and vE_["guest"] == K1 and vE_["host"] == pid and vE_["proposer"] == "guest")
        lE = pe.load_letter(conn, vE_["letter"])
        check("E.3 a REAL letter to the lord, from the writer, carrying the visit",
              bool(lE) and lE["sender_cid"] == K1 and lE["recipient_cid"] == pid
              and midE in (lE.get("matter_ids") or []), str(lE)[:300])
        check("E.4 the draft facts are data, and the empty brief adds nothing",
              (not lE.get("draft")) or (lE["draft"].get("purpose") == "visit_proposal"
                                        and all("arriving on" in f or "writer" in f
                                                for f in lE["draft"]["facts"])), str(lE.get("draft")))
        check("E.5 the card is HELD until he reads the letter", bearer.is_held(conn, midE)
              and midE not in docket_ids() and mine_of(vE) is None)
        for _ in range(2):
            matters.bump_epoch()
            matters.refresh_holds(conn, pid)
        check("E.5b the pulse's sweep leaves the proposal held", bearer.is_held(conn, midE)
              and midE not in docket_ids())
        check("E.6 nobody else writes that week", visits.npc_propose_to_lord(conn, wk + 1, force=True, only=[K2]) is None)
        lord_reads(lE)
        check("E.7 the letter opened, the card is his", midE in docket_ids())
        mE = mine_of(vE)
        check("E.8 and the visit shows, his answer owed", mE and mE["awaiting"] == "my_answer", str(mE))
        gE = matters.act(conn, None, midE, "receive", {}, by_letter=True)
        check("E.9 the book sends the answer by letter to the writer",
              gE.get("reason") == "by_letter" and (gE.get("letter_to") or {}).get("cid") == K1, str(gE))
        sE = post_api.send_letter(SendRequest(recipient_cid=K1, body="",
                                              matters=[{"matter_id": midE, "verb": "receive"}]))
        deliver(sE["letter_id"])
        check("E.10 delivered: agreed", visits.get(conn, vE)["state"] == "agreed")
        snE = pe._reply_snapshot(conn, pe.load_letter(conn, sE["letter_id"]))
        check("E.11 the writer's reply is told the lord agreed",
              any("agreed" in x for x in snE["visit"]), str(snE["visit"]))
        visits.cancel(conn, vE)

    # an unread proposal lapses with no cost
    wk2 = wk + 14
    set_day(wk2)
    vU = visits.npc_propose_to_lord(conn, wk2, force=True, only=[K2])
    check("E.12 a week later another writes", bool(vU))
    if vU:
        opU = op(K2, pid)
        vU_ = visits.get(conn, vU)
        dl = vU_["arrive_day"] - int(vU_.get("road") or 0)
        set_day(dl + 1)
        visits.daily_step(conn, dl + 1)
        check("E.13 never read, it lapses", visits.get(conn, vU)["state"] == "lapsed")
        check("E.14 and an unread letter is not held against him", op(K2, pid) == opU, f"{opU} -> {op(K2, pid)}")
        lU = pe.load_letter(conn, vU_["letter"])
        check("E.15 the lapsed proposal's card is gone from the docket", visits.matter_id(vU) not in docket_ids())
    # a READ one he lets lie costs him 2
    wk3 = ((today() // 7) + 2) * 7 + 1
    set_day(wk3)
    vL = visits.npc_propose_to_lord(conn, wk3, force=True, only=[K3])
    check("E.16 and a third writes", bool(vL))
    if vL:
        vL_ = visits.get(conn, vL)
        lord_reads(pe.load_letter(conn, vL_["letter"]))
        opL = op(K3, pid)
        dl = vL_["arrive_day"] - int(vL_.get("road") or 0)
        set_day(dl + 1)
        visits.daily_step(conn, dl + 1)
        check("E.17 read and let lie, it lapses", visits.get(conn, vL)["state"] == "lapsed")
        check("E.18 and the writer thinks the less of him: -2", op(K3, pid) == opL + visits.LAPSE_REGARD,
              f"{opL} -> {op(K3, pid)}")

    # ================================================================ F
    print("\n--- F: an Invite to the lord, answered face to face ---")
    set_day(today() + 1)
    arrF = today() + 40
    vF = visits.create(conn, pid, R6, "friendship", arrF, 3, "host")
    midF = visits.matter_id(vF)
    cF = raw_card(midF)
    check("F.1 an incoming Invite: will come / decline / another time",
          bool(cF) and cF["kind"] == "visit_invite"
          and [v["id"] for v in cF["verbs"] if v["id"] in matters.VISIT_VERBS]
          == ["will_come", "another_time", "decline"], str(cF and [v["id"] for v in cF["verbs"]]))
    check("F.2 it is held by nothing: a bid made to his face is his to answer", midF in docket_ids())
    rF = matters.act(conn, None, midF, "will_come", {})
    check("F.3 will_come agrees the visit now", rF.get("ok") and visits.get(conn, vF)["state"] == "agreed", str(rF))
    check("F.4 answering it again is refused", matters.act(conn, None, midF, "decline", {}).get("ok") is False)
    vF2 = visits.create(conn, pid, R6, "friendship", arrF + 30, 3, "host")
    rF2 = matters.act(conn, None, visits.matter_id(vF2), "decline", {})
    check("F.5 decline declines it", rF2.get("ok") and visits.get(conn, vF2)["state"] == "declined", str(rF2))
    visits.cancel(conn, vF)
    # another day, face to face, on an invitation: the host answers again at once
    vF3 = visits.create(conn, pid, R6, "friendship", arrF + 60, 3, "host")
    dF3 = arrF + 75
    with Dice(0.9):
        rF3 = matters.act(conn, None, visits.matter_id(vF3), "another_time", {"arrive_day": dF3})
    vF3_ = visits.get(conn, vF3)
    check("F.6 another_time names a day; the host (the keyed rule) agrees to it",
          rF3.get("ok") and vF3_["state"] == "agreed" and vF3_["arrive_day"] == dF3, str(rF3) + str(vF3_))
    check("F.7 a day that cannot be met is refused in words",
          matters.act(conn, None, visits.matter_id(visits.create(conn, pid, R6, "friendship", arrF + 120, 3, "host")),
                      "another_time", {"arrive_day": today()}).get("ok") is False)
    visits.cancel(conn, vF3)

    # the rule itself (no forced dice): a day the NPC is already promised is another time
    print("\n--- H: the rule, unforced ---")
    set_day(today() + 1)
    xa = today() + 90
    vx = visits.create(conn, R2, pid, "friendship", xa, 3, "guest")
    visits.agree(conn, vx)
    vy = visits.create(conn, R2, pid, "friendship", xa + 1, 3, "host")      # the lord asks him for a clashing day
    rr = visits.npc_answer(conn, vy)
    check("H.1 a clash is answered 'another time' with the next free window",
          rr and rr["answer"] == "another_time" and rr["arrive_day"] > xa + 3 and rr["why"] == "overlap", f"{rr} road={visits.get(conn, vy).get('road')} xa={xa}")
    visits.cancel(conn, vx)
    rr2 = visits.npc_answer(conn, vy)
    check("H.2 with the way clear the unforced die gives a real answer",
          rr2 and rr2["answer"] in ("yes", "no", "another_time"), str(rr2))
    check("H.3 the same die gives the same answer (keyed, not random)",
          visits.npc_answer(conn, vy) == rr2)
    visits.cancel(conn, vy)

    # ================================================================ G
    print("\n--- G: duty and the season ---")
    fake = {"id": "x", "guest": R1, "host": pid, "purpose": "friendship", "road": 5,
            "arrive_day": datetime.date(1066, 7, 10).toordinal(), "proposer": "host"}
    p_jul, _ = visits._willingness(conn, fake, R1)
    p_jan, _ = visits._willingness(conn, dict(fake, arrive_day=datetime.date(1067, 1, 10).toordinal()), R1)
    check("G.1 a long winter ride weighs against coming", p_jan < p_jul, f"{p_jan} vs {p_jul}")
    if liege:
        vas = dict(fake, guest=pid, host=liege, purpose="homage", proposer="guest")
        p_h, notes_h = visits._willingness(conn, vas, liege)
        check("G.2 a liege asked to receive his vassal's homage nearly always does",
              p_h >= 0.9 or op(liege, pid) <= -60, f"{p_h} {notes_h}")
        bid = dict(fake, guest=pid, host=liege, purpose="friendship", proposer="host")
        p_d, notes_d = visits._willingness(conn, bid, pid)
        check("G.3 a vassal bidden by his liege nearly always comes",
              p_d >= 0.9 or op(pid, liege) <= -40, f"{p_d} {notes_d}")
    else:
        print("note: no liege; G.2/G.3 not exercised")
    cour = dict(fake, purpose="courtship")
    p_c, _ = visits._willingness(conn, cour, R1)
    check("G.4 the willingness is always within (0, 1)", 0 < p_c < 1 and 0 < p_jul < 1)

    # ================================================================ Z
    print("\n--- Z: wiring ---")
    src = open(os.path.join(os.path.dirname(__file__), "..", "post_api.py"), encoding="utf-8").read()
    check("Z.1 reading a letter tells the visits (post_api wired)", "on_letter_read" in src)
    msrc = open(os.path.join(os.path.dirname(__file__), "..", "main.py"), encoding="utf-8").read()
    check("Z.2 visits_api is mounted and rebound", "visits_api.router" in msrc and '"visits_api"' in msrc)
    # The proposal's instruction lives in word.LETTER_PURPOSES['visit_proposal'] (the
    # drafter's own purpose channel), so VISIT_PROPOSAL_BRIEF stays empty; the reply
    # brief is written (orchestrator, 11-05).
    from db import word as _w
    check("Z.3 the visit prompts are written where the drafters read them",
          visits.VISIT_PROPOSAL_BRIEF == "" and bool(pe.VISIT_REPLY_BRIEF)
          and "visit_proposal" in _w.LETTER_PURPOSES)
    return _end()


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
