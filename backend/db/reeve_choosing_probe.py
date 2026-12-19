"""
reeve_choosing_probe.py - the towns' yearly choosing of their reeves (Living Towns, db/reeve_choosing.py).

Offline, on a COPY of the world (no server; the model is off):
    backend\\.venv\\Scripts\\python.exe backend\\db\\run_probes.py --probe reeve_choosing_probe

The cast is FIXTURES in the lord's seat county (Villages, each with a head, a big house for him and
two smaller houses with an adult commoner apiece), so the probe holds on any world.

  A  the pass: every listed place gets ONE store entry on Michaelmas; a second pass the same day
     (and the store's round trip through a save: the matters whitelist) changes nothing; a pass
     within 30 days of Michaelmas still chooses (a jump over the day), a later one does not
  B  who the town chooses: a clean head is kept; a head two WRITTEN souls know the embezzlement of
     (counted on KNOWS_DEED, not through the public deeds) is replaced by the first eligible notable
     and HEADS moves (kind 'reeve', since Michaelmas); an unknown-doer via, a disbelieved deed, thin
     knowers, a single witness do NOT count; a head seven years in office changes on a stable roll
     (and a young one never); a dead head and a gaoled one are replaced; a town with nobody fit
     for a dead head mints one; the sole innkeeper, a child, a noble and a titled soul are not chosen
  C  unvisited places are raised ONLY for the places in the list
  D  the letter: one per place through the real letter path, held on the lord, model-written later
     (the draft carries the facts), stamped with the matter id; under no model the plain marker body
     stands; unread, the matter is hidden from the docket; read, it shows
  E  the matter: confirm_reeve / overrule_reeve (never the council's 'overrule'), labels, choices
     ("Name X (what)", "Keep X"), the letter's footer rows act at once (direct), confirm changes
     nothing, overrule moves HEADS (kind 'lord'), records the PUBLIC deed with the town told, a second
     overrule is refused, a name not offered is refused, keeping the old head restores his tenure
  F  the town's choice dies before the lord answers: nothing to answer; lapsed at its day: the
     town's choice stands
  G  face to face: a head in the lord's talk joins the held card to the docket
  H  render day: overruling on the account day tells the ride's record
  I  a save mid-choosing is healed (the head moves, one letter); two towns the same day, two letters
  J  the rider: a village with no courier sends by a living adult resident who is not its head
  K  the calendar's Michaelmas custom, the Towns book's line, the deed's registration and rendering,
     the render ride's skim made known to written souls of the place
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


YEAR = 1066


def main_():
    import main as m
    from db import (bearer, calendar_view, clergy_gen, deed_catalog, deeds, finance_engine as fe,
                    matter_post, matters, name_knowledge, post_engine as pe, render_ride,
                    reeve_choosing as rch, reeves, shop_names, towns_book, virtues, word)
    from db.placeholder_generator import generate_dob, insert_placeholder_char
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
    M = rch.michaelmas_ord(YEAR)
    TODAY = datetime.date.fromordinal(M)

    def set_day(d_ord, minute=480):
        conn.execute("MATCH (g:GameState) SET g.current_date = $d, g.current_time = $t",
                     {"d": datetime.date.fromordinal(int(d_ord)), "t": int(minute)})
        matters.bump_epoch()

    def reset_store():
        ms = matters.load_matters_state(conn)
        ms["reeve_choices"] = {}
        ms["bearer"] = {}
        ms["matter_post"] = {}
        matters.save_matters_state(conn, ms)
        matters.bump_epoch()

    def model_off(flag):
        os.environ["SOVEREIGN_NO_LLM"] = "1" if flag else "0"

    # ------------------------------------------------------------------ the fixtures
    def mk_soul(cid, name, age, anchor, placeholder=True, noble=False, roles=None):
        insert_placeholder_char(conn, cid, name, generate_dob(age, TODAY), "Male",
                                is_noble=noble, roles=roles or ["Resident"])
        conn.execute("MATCH (c:Character {id: $c}) SET c.is_placeholder = $p",
                     {"c": cid, "p": bool(placeholder)})
        clergy_gen._locate(conn, cid, anchor)
        return cid

    def mk_struct(sid, bid, w, kind="Residential", sub=""):
        blob = {"charter_category": kind}
        if sub:
            blob["charter_subcategory"] = sub
        create_full(conn, "LocationNode", {"id": bid, "name": f"House {bid}", "type": "Structure",
                                           "width": float(w), "height": float(w),
                                           "blob": json.dumps(blob)})
        conn.execute("MATCH (s:LocationNode {id: $s}), (b:LocationNode {id: $b}) "
                     "CREATE (s)-[:CONTAINS]->(b)", {"s": sid, "b": bid})

    FIX = {}

    def mk_village(tag, sid=None, with_candidates=True, head_age=44, since=None):
        since = (M - 400) if since is None else since
        sid = sid or f"rcv_{tag}"
        create_full(conn, "LocationNode", {"id": sid, "name": f"Fixtureby {tag}", "type": "Village",
                                           "blob": "{}"})
        conn.execute("MATCH (co:LocationNode {id: $c}), (v:LocationNode {id: $v}) "
                     "CREATE (co)-[:CONTAINS]->(v)", {"c": county, "v": sid})
        mk_struct(sid, f"{sid}_hc", 30)                    # his house: the largest
        if with_candidates:
            mk_struct(sid, f"{sid}_ha", 20)
            mk_struct(sid, f"{sid}_hb", 10)
        head = reeves.ensure_reeve(conn, sid)
        if since is not None:
            conn.execute("MATCH (c:Character {id: $c})-[h:HEADS]->(l:LocationNode {id: $l}) "
                         "SET h.since_day = $d", {"c": head, "l": sid, "d": int(since)})
        a = b = ""
        if with_candidates:
            a = mk_soul(f"rcc_{tag}_a", f"Alfred of {tag}", 41, f"{sid}_ha")
            b = mk_soul(f"rcc_{tag}_b", f"Bertram of {tag}", 38, f"{sid}_hb")
        FIX[tag] = {"sid": sid, "head": head, "a": a, "b": b}
        return FIX[tag]

    def heads_row(sid):
        r = rows(conn, "MATCH (c:Character)-[h:HEADS]->(l:LocationNode {id: $l}) "
                       "RETURN c.id, coalesce(h.kind, ''), coalesce(h.since_day, 0) "
                       "ORDER BY coalesce(h.since_day, 0) DESC, c.id", {"l": sid})
        return rows_head(r)

    def rows_head(r):
        return r[0] if r else ("", "", 0)

    def know_embezzlement(head, sid, knowers, via="told", tag="x", belief=None):
        did = deeds.record(conn, "embezzlement", head, victim_id=pid, place_id=sid,
                           county_id=county, minute=(M - 30) * 1440, origin="overnight",
                           deed_id=f"deed_rcprobe_{tag}", ref_id=f"settlement_{sid}")
        for k in knowers:
            kw = {"queue": False}
            if belief:
                kw["belief"] = belief
            deeds.learn(conn, k, did, via, (M - 30) * 1440, **kw)
        return did

    def card_of(mid):
        ms = matters.build(conn, pid, write=False, light=True)[0]
        return next((x for x in ms if x["id"] == mid), None)

    def docket_ids():
        return {x["id"] for x in matters.docket(conn, pid)}

    # the stage: Michaelmas morning, a clean store, the model off for the drafter
    set_day(M)
    reeves.ensure_reeves(conn)
    reset_store()
    model_off(False)
    pe_letters_before = {l["id"] for l in pe.all_letters(conn)}

    V = {}
    V["clean"] = mk_village("clean")
    V["crook"] = mk_village("crook")
    V["blind"] = mk_village("blind")          # witnesses that do not count
    V["dead"] = mk_village("dead")
    V["gaol"] = mk_village("gaol")
    V["bare"] = mk_village("bare", with_candidates=False)     # nobody fit: a dead head's place
    # long: one place whose stable roll says change, one that says keep, one too young for it
    k, change_sid, keep_sid = 0, None, None
    while change_sid is None or keep_sid is None:
        k += 1
        cand = f"rcv_long{k}"
        roll = rch._h01(f"reeve_long|{cand}|{YEAR}")
        if roll < rch.LONG_CHANGE_P and change_sid is None:
            change_sid = cand
        elif roll >= rch.LONG_CHANGE_P and keep_sid is None:
            keep_sid = cand
        if k > 400:
            break
    V["long_yes"] = mk_village("long_yes", sid=change_sid, since=M - 8 * 365)
    V["long_no"] = mk_village("long_no", sid=keep_sid, since=M - 8 * 365)
    V["young"] = mk_village("young", sid=change_sid.replace("rcv_long", "rcv_young"),
                            since=M - 3 * 365)
    # the roll for the young one: whatever it is, three years never qualifies
    # --- the witnesses
    w1 = mk_soul("rcw_c1", "Wystan the Clerk", 50, V["crook"]["sid"], placeholder=False)
    w2 = mk_soul("rcw_c2", "Wilfred the Reeve's Neighbour", 47, V["crook"]["sid"], placeholder=False)
    know_embezzlement(V["crook"]["head"], V["crook"]["sid"], [w1, w2], tag="crook")
    b1 = mk_soul("rcw_b1", "Osric the Blind", 52, V["blind"]["sid"], placeholder=False)
    b2 = mk_soul("rcw_b2", "Oswin the Deaf", 53, V["blind"]["sid"], placeholder=False)
    b3 = mk_soul("rcw_b3", "Oda the Thin", 49, V["blind"]["sid"], placeholder=True)
    know_embezzlement(V["blind"]["head"], V["blind"]["sid"], [b1], via="saw_unknown", tag="blind1")
    know_embezzlement(V["blind"]["head"], V["blind"]["sid"], [b2], via="told", tag="blind2",
                      belief="disbelieved")
    # a thin soul holds no deed in play: the fixture gives one the edge by hand, and it must not count
    d_thin = know_embezzlement(V["blind"]["head"], V["blind"]["sid"], [], tag="blind3")
    deeds.learn(conn, b3, d_thin, "told", (M - 30) * 1440, queue=False)
    # the dead head and the gaoled one
    conn.execute("MATCH (c:Character {id: $c}) SET c.is_dead = true", {"c": V["dead"]["head"]})
    tit = rows(conn, "MATCH (t:TitleNode) RETURN t.id ORDER BY t.id LIMIT 1")
    gaoled_ok = False
    if tit:
        from db import dungeon
        gaoled_ok = bool(dungeon.capture(conn, V["gaol"]["head"], tit[0][0], M - 5, "probe"))
    check("0.1 the fixtures stand (9 villages with heads; the gaoled head is held)",
          len(V) == 9 and all(v["head"] for v in V.values()) and (gaoled_ok or not tit),
          str({k_: v["head"] for k_, v in V.items()}))

    listed = [p[0] for p in rch.places(conn, pid)]
    check("0.2 the choosing list is the seat county's villages and towns (fixtures in it)",
          all(v["sid"] in listed for v in V.values()) and len(listed) >= len(V), str(listed))

    # the raise step is watched: it must run only for the listed places
    from db import generate_on_demand
    raised = []
    real_ekat = generate_on_demand.ensure_keepers_and_titles

    def spy_ekat(c, sid, budget=8):
        raised.append(sid)
        return real_ekat(c, sid, budget=budget)
    generate_on_demand.ensure_keepers_and_titles = spy_ekat

    # ================================================================= A: the pass
    print("\n--- A: the pass ---")
    chose = rch.daily_pass(conn, M)
    rc = rch.load(conn)
    check("A.1 every listed place has ONE store entry for the year on Michaelmas",
          all(isinstance(rc.get(s), dict) and int(rc[s]["year"]) == YEAR for s in listed)
          and chose >= len(V),
          f"{len(rc)} entries, {len(listed)} listed")
    snap = json.dumps(rc, sort_keys=True)
    letters_1 = {l["id"] for l in pe.all_letters(conn)} - pe_letters_before
    again = rch.daily_pass(conn, M)
    letters_2 = {l["id"] for l in pe.all_letters(conn)} - pe_letters_before
    check("A.2 a second pass the same day is a no-op (store and letters unchanged)",
          again == 0 and json.dumps(rch.load(conn), sort_keys=True) == snap and letters_1 == letters_2,
          f"again={again}")
    ms = matters.load_matters_state(conn)
    matters.save_matters_state(conn, ms)
    check("A.3 the store survives a save and a reload (the matters whitelist, STATE_DEFAULT)",
          json.dumps(rch.load(conn), sort_keys=True) == snap
          and "reeve_choices" in matters.STATE_DEFAULT)
    check("A.4 the raise step ran only for places in the list",
          set(raised) <= set(listed) and V["clean"]["sid"] in raised, str(sorted(set(raised))[:6]))
    generate_on_demand.ensure_keepers_and_titles = real_ekat
    # the jump: no entry for a place, 11 days after Michaelmas - it still chooses; 40 days after - not
    # (the 40-day pass also lapses every open choosing: the whole store is put back after)
    ms_snapshot = json.loads(json.dumps(matters.load_matters_state(conn)))
    sid_j = V["clean"]["sid"]
    rch.save(conn, {})
    set_day(M + 11)
    rch.daily_pass(conn, M + 11)
    e_j = rch.load(conn).get(sid_j)
    check("A.5 a pass 11 days after Michaelmas (a jump over the day, no entry yet) still chooses, "
          "as of Michaelmas",
          bool(e_j) and e_j["day"] == M and e_j["year"] == YEAR
          and all(s in rch.load(conn) for s in listed))
    rch.save(conn, {})
    set_day(M + 40)
    rch.daily_pass(conn, M + 40)
    check("A.6 a pass 40 days after Michaelmas does not choose", not rch.load(conn))
    matters.save_matters_state(conn, ms_snapshot)      # the store AND the bearer's holds, as they were
    set_day(M)

    # ================================================================= B: who the town chooses
    print("\n--- B: who the town chooses ---")
    rc = rch.load(conn)
    e = rc[V["clean"]["sid"]]
    check("B.1 a clean sitting reeve is KEPT (HEADS untouched)",
          e["kind"] == "kept" and e["chosen"] == V["clean"]["head"] and not e["why"]
          and heads_row(V["clean"]["sid"])[0] == V["clean"]["head"]
          and heads_row(V["clean"]["sid"])[2] != M, str(e))
    e = rc[V["crook"]["sid"]]
    h = heads_row(V["crook"]["sid"])
    check("B.2 a reeve two WRITTEN souls know the embezzlement of is replaced: why 'crooked', "
          "the first eligible notable, HEADS moved (kind 'reeve', since Michaelmas)",
          e["kind"] == "new" and e["why"] == "crooked" and e["chosen"] == V["crook"]["a"]
          and e["sitting"] == V["crook"]["head"] and h[0] == V["crook"]["a"]
          and h[1] == "reeve" and h[2] == M, f"{e} {h}")
    check("B.2b ...the count is on KNOWS_DEED (the skim is a PRIVATE deed, common_knowledge never "
          "sees it) and is 2",
          deed_catalog.CATALOG["embezzlement"].publicity == "private"
          and rch.crooked_witnesses(conn, V["crook"]["sid"], V["crook"]["head"], M) == 2)
    e = rc[V["blind"]["sid"]]
    check("B.3 an unknown-doer via, a disbelieved deed and a thin knower do not count: kept",
          e["kind"] == "kept" and e["why"] == ""
          and rch.crooked_witnesses(conn, V["blind"]["sid"], V["blind"]["head"], M) == 0,
          f"{e} n={rch.crooked_witnesses(conn, V['blind']['sid'], V['blind']['head'], M)}")
    # a single witness is not enough: one written soul learns the deed in the blind village
    know_embezzlement(V["blind"]["head"], V["blind"]["sid"], [b1], via="told", tag="blind4")
    check("B.3b one believing witness is still not two",
          rch.crooked_witnesses(conn, V["blind"]["sid"], V["blind"]["head"], M) == 1)
    know_embezzlement(V["blind"]["head"], V["blind"]["sid"], [b2], via="told", tag="blind5")
    check("B.3c a second believing witness makes two",
          rch.crooked_witnesses(conn, V["blind"]["sid"], V["blind"]["head"], M) == 2)
    d1 = rch.decide(conn, V["long_yes"]["sid"], M)
    d2 = rch.decide(conn, V["long_yes"]["sid"], M)
    e = rc[V["long_yes"]["sid"]]
    check("B.4 a head seven years in office changes when the stable roll says so (the same answer "
          "twice)", d1 == d2 and e["kind"] == "new" and e["why"] == "long"
          and e["chosen"] == V["long_yes"]["a"], f"{e}")
    e = rc[V["long_no"]["sid"]]
    check("B.4b ...and is kept when the roll says keep", e["kind"] == "kept"
          and rch.decide(conn, V["long_no"]["sid"], M)["why"] == "", str(e))
    es = rc[V["young"]["sid"]]
    check("B.4c ...a head of three years is never 'long'", es["why"] != "long", str(es))
    e = rc[V["dead"]["sid"]]
    check("B.5 a dead head is replaced by the first eligible notable (and the dead edge is gone)",
          e["kind"] == "new" and e["why"] == "dead" and e["chosen"] == V["dead"]["a"]
          and heads_row(V["dead"]["sid"])[0] == V["dead"]["a"]
          and len(rows(conn, "MATCH (c:Character)-[:HEADS]->(l:LocationNode {id: $l}) RETURN c.id",
                       {"l": V["dead"]["sid"]})) == 1, str(e))
    e = rc[V["gaol"]["sid"]]
    check("B.6 a gaoled head is replaced",
          e["kind"] == "new" and e["why"] == "gaoled" and e["chosen"] == V["gaol"]["a"], str(e))
    # a place with no one fit and a dead head: the town mints one (the office cannot stand empty)
    bare2 = mk_village("bare2", with_candidates=False)
    conn.execute("MATCH (c:Character {id: $c}) SET c.is_dead = true", {"c": bare2["head"]})
    rc_b = rch.load(conn)
    ok_b = rch.choose_place(conn, pid, bare2["sid"], "Fixtureby bare2", M, rc_b)
    eb = rc_b.get(bare2["sid"]) or {}
    check("B.7 ...a dead head and nobody fit: the town mints one (alive, adult, HEADS moved)",
          ok_b and eb.get("kind") == "new" and eb.get("why") == "dead"
          and eb.get("chosen") not in ("", bare2["head"]) and rch._alive(conn, eb["chosen"])
          and heads_row(bare2["sid"])[0] == eb["chosen"], str(eb))

    # eligibility: a child, a noble, a titled soul, the sole innkeeper
    t_age = TODAY
    kid = mk_soul("rcx_kid", "Little Edric", 10, V["clean"]["sid"])
    nob = mk_soul("rcx_nob", "Sir Hugh", 40, V["clean"]["sid"], noble=True)
    ttl = mk_soul("rcx_ttl", "Titled Tom", 40, V["clean"]["sid"])
    if tit:
        conn.execute("MATCH (c:Character {id: $c}), (t:TitleNode {id: $t}) "
                     "CREATE (c)-[:HOLDS_TITLE]->(t)", {"c": ttl, "t": tit[0][0]})
    ok_a = rch._eligible(conn, V["clean"]["a"], t_age)
    check("B.8 an adult commoner is eligible; a child, a noble, a titled soul are not",
          ok_a and not rch._eligible(conn, kid, t_age) and not rch._eligible(conn, nob, t_age)
          and (not tit or not rch._eligible(conn, ttl, t_age)))
    inn_v = mk_village("inn", with_candidates=True)
    mk_struct(inn_v["sid"], f"{inn_v['sid']}_inn", 15, kind="Hospitality", sub="Inn")
    keeper = mk_soul("rcx_innkeeper", "Isaac the Innkeeper", 45, f"{inn_v['sid']}_inn")
    real_keeper = shop_names._living_keeper

    def fake_keeper(c, bid, sub):
        if bid == f"{inn_v['sid']}_inn":
            return {"cid": keeper, "name": "Isaac", "gender": "Male", "dob": None}
        return real_keeper(c, bid, sub)
    shop_names._living_keeper = fake_keeper
    try:
        sole = rch._sole_innkeepers(conn, inn_v["sid"])
        cands = [c for c, _w in rch.candidates(conn, inn_v["sid"], {inn_v["head"]}, M)]
        notables = [c for c, _w, _p in reeves.town_notables(conn, inn_v["sid"], 12)]
        check("B.9 the keeper of the town's ONLY inn is not chosen (he stands in the notables, "
              "and is barred from the picks)",
              sole == {keeper} and keeper in notables and keeper not in cands and cands
              and cands[0] == inn_v["a"], f"{sole} {cands} {notables}")
        mk_struct(inn_v["sid"], f"{inn_v['sid']}_inn2", 14, kind="Hospitality", sub="Inn")
        check("B.9b ...with two inns neither keeper is barred", rch._sole_innkeepers(conn, inn_v["sid"]) == set())
        # the overrule choices bar him too (decision 10)
        e_inn = {"year": YEAR, "day": M, "kind": "kept", "chosen": inn_v["head"],
                 "sitting": inn_v["head"], "style": "Reeve", "place": "Fixtureby inn"}
        conn.execute("MATCH (s:LocationNode {id: $s})-[r:CONTAINS]->(b:LocationNode {id: $b}) DELETE r",
                     {"s": inn_v["sid"], "b": f"{inn_v['sid']}_inn2"})
        ch = {c["id"] for c in rch.matter_choices(conn, pid, inn_v["sid"], e_inn)}
        check("B.9c the lord's overrule choices bar the sole innkeeper as well",
              keeper not in ch and inn_v["a"] in ch, str(ch))
    finally:
        shop_names._living_keeper = real_keeper

    # ================================================================= D: the letters
    print("\n--- D: the letters ---")
    rc = rch.load(conn)
    mine = {s: rc[s] for s in (v["sid"] for v in V.values()) if s in rc}
    lets = {l["id"]: l for l in pe.all_letters(conn)}
    per = {}
    for s, e in mine.items():
        if e.get("letter_id"):
            per.setdefault(s, []).append(lets.get(e["letter_id"]))
    check("D.1 ONE letter per place per year, through the real letter path",
          len(per) == len(mine) and all(len(v) == 1 and v[0] for v in per.values()),
          f"{len(per)} of {len(mine)}")
    crook_l = per[V["crook"]["sid"]][0]
    dr = crook_l.get("draft") or {}
    check("D.2 the head writes it: sender the chosen, to the lord, soul-voiced draft purpose "
          "'reeve_choice', queued, no body yet (the model writes it later)",
          crook_l["sender_cid"] == V["crook"]["a"] and crook_l["recipient_cid"] == pid
          and dr.get("purpose") == "reeve_choice" and not crook_l.get("body")
          and crook_l.get("state") == "queued", str((crook_l.get("sender_cid"), dr.get("purpose"))))
    facts = " ".join(dr.get("facts") or [])
    check("D.3 its facts name the place, the year, the chosen, the one set aside and the why",
          "Fixtureby crook" in facts and str(YEAR) in facts and "Alfred of crook" in facts
          and rch._name(conn, V["crook"]["head"]) in facts and "kept back coin" in facts, facts[:300])
    kept_l = per[V["clean"]["sid"]][0]
    check("D.3b a kept head writes it himself ('kept')",
          kept_l["sender_cid"] == V["clean"]["head"]
          and any("has kept" in f for f in (kept_l.get("draft") or {}).get("facts") or []))
    mid_c = rch.matter_id(V["crook"]["sid"], YEAR)
    check("D.4 the letter carries the matter's id (LetterPanel's chips) and bearer holds the card on it",
          mid_c in (crook_l.get("matter_ids") or [])
          and (bearer._load(conn)["holds"].get(mid_c) or {}).get("letter") == crook_l["id"])
    check("D.5 the purpose is registered with the drafter and routes to the lord",
          "reeve_choice" in word.LETTER_PURPOSES and "reeve_choice" in bearer.HELD_KINDS)
    check("D.6 unread, the matter is hidden from the docket view; the engines still see it",
          mid_c not in docket_ids() and card_of(mid_c) is not None)
    # no model at all: the plain marker body stands in at once
    model_off(True)
    probe_e = dict(rc[V["crook"]["sid"]])
    lid_nm = rch.send_letter(conn, pid, V["crook"]["sid"], probe_e)
    nm_letter = pe.load_letter(conn, lid_nm) if lid_nm else None
    check("D.7 with no model the plain marker body stands (never a canned voice)",
          bool(nm_letter) and nm_letter.get("body") == pe.NO_LLM_MARKER and not nm_letter.get("draft"))
    model_off(False)
    bearer.release_letter(conn, crook_l["id"])
    check("D.8 once the lord reads it the matter joins the docket (and he now knows the names)",
          mid_c in docket_ids() and name_knowledge.knows_name(conn, pid, V["crook"]["a"])
          and name_knowledge.knows_name(conn, pid, V["crook"]["head"]))

    # ================================================================= E: the matter
    print("\n--- E: the matter ---")
    card = card_of(mid_c)
    vids = [v["id"] for v in (card or {}).get("verbs", [])]
    ov = next((v for v in (card or {}).get("verbs", []) if v["id"] == "overrule_reeve"), {})
    cf = next((v for v in (card or {}).get("verbs", []) if v["id"] == "confirm_reeve"), {})
    check("E.1 the card offers confirm_reeve ('Confirm') and overrule_reeve ('Overrule'), never the "
          "council's own 'overrule'",
          card and "confirm_reeve" in vids and "overrule_reeve" in vids and "overrule" not in vids
          and cf.get("label") == "Confirm" and ov.get("label") == "Overrule"
          and card["source"] == "choosing" and card["kind"] == "reeve_choice", str(vids))
    labels = [c["label"] for c in ov.get("choices") or []]
    ids_ov = [c["id"] for c in ov.get("choices") or []]
    check("E.2 the overrule choices stand alone at a letter's foot: 'Keep X' for the old head, "
          "'Name X (what)' for the others",
          any(l.startswith("Keep ") for l in labels)
          and any(l.startswith("Name ") for l in labels)
          and V["crook"]["head"] in ids_ov and V["crook"]["b"] in ids_ov
          and V["crook"]["a"] not in ids_ov, str(labels))
    foot = matter_post.matters_on_letter(conn, pid, pe.load_letter(conn, crook_l["id"]))
    row = next((r for r in foot if r["id"] == mid_c), None)
    fv = [v["id"] for v in (row or {}).get("verbs", [])]
    check("E.3 the letter's footer carries both verbs and routes away answers through letter-form (deferred)",
          row is not None and "confirm_reeve" in fv and "overrule_reeve" in fv
          and "choosing" not in matter_post.DIRECT_SOURCES
          and matter_post.route(conn, pid, card, "confirm_reeve")[0] == "deferred")
    # E: confirm on the clean village's matter (gate -> by_letter, then landed execution)
    mid_k = rch.matter_id(V["clean"]["sid"], YEAR)
    bearer.release_letter(conn, kept_l["id"])
    hb = heads_row(V["clean"]["sid"])
    g_k = matters.act(conn, pid, mid_k, "confirm_reeve", {}, by_letter=True)
    check("E.3b away confirm from the book returns by_letter addressed to the town head",
          g_k.get("ok") is False and g_k.get("reason") == "by_letter"
          and (g_k.get("letter_to") or {}).get("cid") == V["clean"]["head"], str(g_k))
    r = matters.act(conn, pid, mid_k, "confirm_reeve", {}, by_letter=False)
    check("E.4 confirm changes nothing but the state (HEADS as it was) and settles the matter",
          r.get("ok") and heads_row(V["clean"]["sid"]) == hb
          and rch.load(conn)[V["clean"]["sid"]]["state"] == "confirmed" and card_of(mid_k) is None, str(r))
    r2 = matters.act(conn, pid, mid_k, "confirm_reeve", {}, by_letter=False)
    check("E.4b a second answer is refused (settled)", not r2.get("ok"), str(r2))
    # E: overrule at the crooked place: the lord names Bertram instead of Alfred
    sid_c = V["crook"]["sid"]
    bad = matters.act(conn, pid, mid_c, "overrule_reeve", {"choice": "no_such_soul"}, by_letter=False)
    check("E.5 a name the town cannot put forward is refused; the matter stands",
          not bad.get("ok") and card_of(mid_c) is not None, str(bad))
    nothing = matters.act(conn, pid, mid_c, "overrule_reeve", {}, by_letter=False)
    check("E.5b an overruling that names no one is refused", not nothing.get("ok"), str(nothing))
    r = matters.act(conn, pid, mid_c, "overrule_reeve", {"choice": V["crook"]["b"]}, by_letter=False)
    hh = heads_row(sid_c)
    e = rch.load(conn)[sid_c]
    check("E.6 overrule moves HEADS to the lord's pick (kind 'lord', since today) and closes the matter",
          r.get("ok") and hh[0] == V["crook"]["b"] and hh[1] == "lord" and hh[2] == M
          and e["state"] == "overruled" and e["final"] == V["crook"]["b"] and card_of(mid_c) is None, str(r))
    did = f"deed_overrule_choice_{sid_c}_{YEAR}"
    dd = deeds.get(conn, did)
    inv = deeds.involved(conn, did) if dd else []
    told = rows(conn, "MATCH (c:Character)-[r:KNOWS_DEED]->(d:Deed {id: $d}) RETURN c.id, r.via "
                      "ORDER BY c.id", {"d": did})
    knowers = {t[0]: t[1] for t in told}
    check("E.7 the PUBLIC deed is recorded (actor the lord, victim the town's chosen) and the written "
          "souls of the place are told at once",
          dd is not None and (pid, "actor") in inv and (V["crook"]["a"], "victim") in inv
          and deed_catalog.CATALOG["overrule_choice"].publicity == "public"
          and knowers.get("rcw_c1") == "told" and knowers.get("rcw_c2") == "told" and knowers.get(pid) == "did",
          f"{inv} {knowers}")
    r = matters.act(conn, pid, mid_c, "overrule_reeve", {"choice": V["crook"]["a"]}, by_letter=False)
    check("E.8 a second overruling of the same choosing is refused", not r.get("ok")
          and heads_row(sid_c)[0] == V["crook"]["b"], str(r))
    # E: overruling in favour of the old reeve restores his tenure and kind (not 'the lord's choice')
    sid_l = V["long_yes"]["sid"]
    mid_l = rch.matter_id(sid_l, YEAR)
    bearer.release_letter(conn, per[sid_l][0]["id"])
    old_head = V["long_yes"]["head"]
    r = matters.act(conn, pid, mid_l, "overrule_reeve", {"choice": old_head}, by_letter=False)
    hh = heads_row(sid_l)
    check("E.9 overruling to KEEP the old reeve returns him with his own tenure and kind (the seven-year "
          "clock is not reset, he is not the lord's appointee)",
          r.get("ok") and hh[0] == old_head and hh[1] == "reeve" and hh[2] == M - 8 * 365, f"{r} {hh}")

    # ================================================================= F: the chosen dies; the day lapses
    print("\n--- F: the chosen dies; unanswered ---")
    sid_d = V["dead"]["sid"]
    mid_d = rch.matter_id(sid_d, YEAR)
    conn.execute("MATCH (c:Character {id: $c}) SET c.is_dead = true", {"c": V["dead"]["a"]})
    matters.bump_epoch()
    r = matters.act(conn, pid, mid_d, "confirm_reeve", {}, by_letter=False)
    check("F.1 the town's choice dies before the lord answers: nothing to answer (the card is gone)",
          card_of(mid_d) is None and not r.get("ok"), str(r))
    rch.daily_pass(conn, M + 2)
    check("F.2 the pass closes it (lapsed, the chosen died)",
          rch.load(conn)[sid_d]["state"] == "lapsed")
    sid_g = V["blind"]["sid"]
    hb = heads_row(sid_g)
    set_day(M + 31)
    rch.daily_pass(conn, M + 31)
    e = rch.load(conn)[sid_g]
    check("F.3 unanswered at its day the matter lapses and the town's choice stands (HEADS as it was)",
          e["state"] == "lapsed" and heads_row(sid_g) == hb and card_of(rch.matter_id(sid_g, YEAR)) is None,
          str(e))
    set_day(M)

    # ================================================================= G: face to face
    print("\n--- G: face to face ---")
    reset_store()
    rc_g = rch.load(conn)
    sid_f = V["clean"]["sid"]
    rch.choose_place(conn, pid, sid_f, "Fixtureby clean", M, rc_g)
    mid_f = rch.matter_id(sid_f, YEAR)
    held = bearer.is_held(conn, mid_f)
    pre = [x["id"] for x in matters.for_members(conn, pid, [V["clean"]["head"]], fresh=True)]
    check("G.1 the letter unread, a head who stands before the lord in talk offers the chips "
          "(the held card joins the docket)",
          held and mid_f in pre and not bearer.is_held(conn, mid_f), f"held={held} pre={pre}")
    chip = matters.resolve_chip(conn, pid, V["clean"]["head"], mid_f, "confirm_reeve")
    check("G.2 the chip resolves against a fresh docket", chip.get("ok"), str(chip))

    # ================================================================= H: render day
    print("\n--- H: render day ---")
    reset_store()
    rc_h = rch.load(conn)
    sid_r = V["crook"]["sid"]
    # the town chooses again for 1066 at the crooked place (its head now Bertram, 'lord'): keep it open
    sid_h = V["young"]["sid"]
    rch.choose_place(conn, pid, sid_h, "Fixtureby young", M, rc_h)
    set_day(M + 2)
    st = fe._load_state(conn)
    old_h = rc_h[sid_h]["chosen"]
    st["render_rides"] = {"mkey": "1066-10", "county": county, "day": M + 2,
                          "towns": {sid_h: {"name": "Fixtureby young", "style": "Reeve",
                                            "head": old_h, "share_d": 1, "robbed_d": 0,
                                            "skim_d": 0, "delivered_d": 1, "outlaw": ""}}}
    fe._save_state(conn, st)
    pick = next((c["id"] for c in rch.matter_choices(conn, pid, sid_h, rc_h[sid_h])
                 if c["id"] != old_h), "")
    r = matters.act(conn, pid, rch.matter_id(sid_h, YEAR), "overrule_reeve", {"choice": pick},
                    by_letter=False)
    st = fe._load_state(conn)
    check("H.1 overruling on the account day tells the ride's record (render day brings the new head)",
          r.get("ok") and st["render_rides"]["towns"][sid_h]["head"] == pick, str(r))
    set_day(M)

    # ================================================================= I: a save mid-choosing; two towns
    print("\n--- I: a save mid-choosing; two towns, one day ---")
    reset_store()
    sid_s = V["crook"]["sid"]
    rc_i = rch.load(conn)
    v_new = V["long_no"]
    # a cut-short choosing: the entry is written, nothing else done
    rc_i[v_new["sid"]] = {"year": YEAR, "day": M, "kind": "new", "why": "crooked",
                          "chosen": v_new["b"], "sitting": v_new["head"],
                          "sitting_since": M - 8 * 365, "sitting_kind": "reeve", "style": "Reeve",
                          "place": "Fixtureby long_no", "state": "open", "applied": False,
                          "letter_id": "", "answered_day": 0}
    rch.save(conn, rc_i)
    n0 = len(pe.all_letters(conn))
    rch.daily_pass(conn, M)
    rch.daily_pass(conn, M)
    e = rch.load(conn)[v_new["sid"]]
    check("I.1 a save that cut a choosing short is healed by the next pass: the head moves and ONE "
          "letter goes (and not twice)",
          heads_row(v_new["sid"])[0] == v_new["b"] and e.get("applied") and bool(e.get("letter_id"))
          and sum(1 for l in pe.all_letters(conn) if l.get("sender_cid") == v_new["b"]
                  and (l.get("draft") or {}).get("purpose") == "reeve_choice") == 1, str(e))
    es = rch.load(conn)
    two = [s for s in (V["clean"]["sid"], V["crook"]["sid"]) if es.get(s, {}).get("letter_id")]
    ltr = [es[s]["letter_id"] for s in two]
    check("I.2 two towns' letters the same day are two letters with their own matters and holds",
          len(two) == 2 and len(set(ltr)) == 2
          and all(bearer.is_held(conn, rch.matter_id(s, YEAR)) for s in two), str(two))

    # ================================================================= J: the rider
    print("\n--- J: the rider ---")
    sid_j2 = V["young"]["sid"]
    rider = pe._rider_for(conn, sid_j2, set())
    head_j = heads_row(sid_j2)[0]
    check("J.1 a village with no courier or postmaster sends by a living adult resident who is not its head",
          bool(rider) and rider != head_j and rch._alive(conn, rider)
          and rider in {c for c, _r in pe._fort_staff(conn, sid_j2)}, str(rider))
    lonely = mk_village("lonely", with_candidates=False)
    check("J.2 a place with nobody but its head has no rider",
          pe._rider_for(conn, lonely["sid"], set()) is None)
    check("J.3 a rider already away is not sent",
          pe._rider_for(conn, sid_j2, {rider}) != rider)
    # the whole road: the village head's letter (written) leaves the village by that rider
    lid_j = rch.load(conn)[sid_j2].get("letter_id") or ""
    lt = pe.load_letter(conn, lid_j) if lid_j else None
    if lt is not None:
        lt["body"] = "The town has chosen."
        lt.pop("draft", None)
        pe.save_letter(conn, lt)
        runs_before = len(pe._post_runs(conn))
        pe._dispatch_all(conn, [pe.load_letter(conn, lid_j)], pe._now_abs(conn), [])
        l2 = pe.load_letter(conn, lid_j)
        check("J.4 the written letter of a village with no courier LEAVES it (in the rider's hand, or "
              "arrived where the road is too short for a journey) - it no longer waits queued forever",
              l2.get("state") == "in_transit" or l2.get("from_place") == l2.get("to_place")
              or len(pe._post_runs(conn)) > runs_before,
              str((l2.get("state"), l2.get("from_place"), l2.get("to_place"), l2.get("courier_cid"))))
    else:
        check("J.4 the village's letter exists", False, str(lid_j))

    # ================================================================= K: the show
    print("\n--- K: the calendar, the book, the deed ---")
    ctx = calendar_view._Ctx(conn, pid)
    ents = calendar_view._entries_for(ctx, datetime.date(YEAR + 1, 9, 29))
    cust = [x for x in ents if x["kind"] == "custom"]
    check("K.1 the calendar shows Michaelmas's choosing of the reeves (one line for the county, "
          "kind 'custom'), and only on Michaelmas",
          len(cust) == 1 and "reeve" in cust[0]["title"].lower()
          and not [x for x in calendar_view._entries_for(ctx, datetime.date(YEAR + 1, 9, 30))
                   if x["kind"] == "custom"], str(cust))
    book = towns_book.view(conn, pid)
    byid = {p["id"]: p for p in book["places"]}
    s_lord = (byid.get(V["crook"]["sid"]) or {}).get("head") or {}
    s_town = (byid.get(V["dead"]["sid"]) or {}).get("head") or {}
    s_old = (byid.get(V["clean"]["sid"]) or {}).get("head") or {}
    check("K.2 the Towns book's head line comes from HEADS: 'the lord's choice' (kind lord), "
          "'chosen at Michaelmas 1066' (the town's pick), else 'since <date>'",
          s_lord.get("since_s") == "the lord's choice"
          and s_town.get("since_s") == "chosen at Michaelmas 1066"
          and (s_old.get("since_s") or "").startswith("since "), f"{s_lord} {s_town} {s_old}")
    spec = deed_catalog.CATALOG.get("overrule_choice")
    check("K.3 the deed kind is fully registered (catalogue public, REACTIONS, virtues betray Humble)",
          spec is not None and spec.publicity == "public"
          and "overrule_choice" in deed_catalog.REACTIONS
          and virtues.DEED_VIRTUES.get("overrule_choice") == ((), ("Humble",)))
    d_ov = deeds.get(conn, f"deed_overrule_choice_{V['crook']['sid']}_{YEAR}")
    line = deeds.render_known(conn, pid, d_ov, "did", M * 1440) if d_ov else ""
    check("K.4 the deed renders (never silently invisible)", bool(line) and "overrule" in line.lower(), line)
    # the render ride's skim becomes known to written souls of the place (so 'crooked' is reachable)
    sid_z = V["clean"]["sid"]
    z1 = mk_soul("rcw_z1", "Zebedee the Tallyman", 48, sid_z, placeholder=False)
    z3 = mk_soul("rcw_z3", "Zilla the Thin", 48, sid_z, placeholder=True)
    skim = deeds.record(conn, "embezzlement", V["clean"]["head"], victim_id=pid, place_id=sid_z,
                        county_id=county, minute=(M - 1) * 1440, origin="overnight",
                        deed_id="deed_rcprobe_skim", ref_id=f"settlement_{sid_z}")
    render_ride._town_pieces_it_together(conn, skim, sid_z, V["clean"]["head"], (M - 1) * 1440)
    kn = {r_[0]: r_[1] for r_ in rows(conn, "MATCH (c:Character)-[r:KNOWS_DEED]->(d:Deed {id: $d}) "
                                            "RETURN c.id, r.via", {"d": skim})}
    check("K.5 a skim is pieced together by (at most two) written souls of the head's own town, "
          "never a thin one",
          kn.get("rcw_z1") == "evidence" and "rcw_z3" not in kn
          and sum(1 for c_, v_ in kn.items() if v_ == "evidence") <= render_ride.SKIM_KNOWN_MAX, str(kn))
    # the pass runs in the daily block the live clock AND the Span both run
    here = os.path.dirname(os.path.abspath(__file__))
    tsrc = open(os.path.join(here, "..", "tick_engine.py"), encoding="utf-8").read()
    ssrc = open(os.path.join(here, "span_engine.py"), encoding="utf-8").read()
    ok_hook = "reeve_choosing.daily_pass(_conn, day_ord, events)" in tsrc \
        and tsrc.index("finance_engine.daily_pass(_conn, day_ord, events)") \
        < tsrc.index("reeve_choosing.daily_pass(_conn, day_ord, events)") \
        < tsrc.index("word_spread.daily_pass(_conn, day_ord, events")
    check("K.6 the Michaelmas pass sits in tick_engine's day block (beside the finance pass, before "
          "the word) and the Span runs that same block", ok_hook
          and "tick_engine.run_day_passes(new_day_ord, events)" in ssrc)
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
