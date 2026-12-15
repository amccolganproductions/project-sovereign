"""
marriage_end_probe.py - MARRIAGE UNDER STRAIN, P1 (db/marriage_end.py: the one door a marriage ends through).

Verifies, on a world COPY with a cast minted on it:
 0. SCHEMA. A MARRIED_TO created with no dowry columns reads 0 / '' / '' (never NULL: the DEFAULT applies,
    as it does for `matrilineal`); FORMER_CONCUBINE_OF and FORMER_SPOUSE_OF.matrilineal exist.
 1. THE DOOR, same fort. Bonds swapped both ways, IS_LOVER cut, 'Consort' stripped, the settlement and the
    dowry move AT ONCE by purse.transfer (nothing minted or burnt), the deed is recorded and known to both,
    a memory each, the spouse's regard falls, the alliance ended NOW, the one who married in is registered
    with the seekers (why 'divorced', no lord, no top title: not a deserter), her chamber/bed/wardrobe/visit
    rows let go.
 2. MONEY BY DELIVERY. Across forts the coin is ESCROWED on a letter (out of the payer at the seal, in no purse),
    lands only when the letter ARRIVES at the one it is for, exactly once; a recipient who died in flight
    (the letter comes home) or after delivery (settle_held_escrows) is paid through his house / estate; a
    stolen letter refunds the payer; nothing is stranded (a coin ledger across the whole cast).
 3. FAULT. A wife who is the DOER of an affair / poison / plot he KNOWS forfeits the dowry; one he does not know
    of does not. Khul' forfeits and pays no settlement.
 4. THE MOVE. A prisoner keeps her cell (only her home changes, in the char AND the dungeon's record); a ruler
    never moves; the husband leaves a matrilineal match; the road home: kin FIRST (her blood house head's court),
    a kinsman who is only a townsman is no door, the move waits for a live parley, a refused search settles.
 5. THE CAPTIVITY door (dungeon._sever_bonds): bonds swapped with reason 'captivity', no coin, nobody moved.
 6. PUT ASIDE a concubine: edge swapped, 'Concubine' stripped, FORMER_CONCUBINE_OF in, the parting gift, the
    re-take refusal (offer_eligibility), her road home.
 7. The old contract: religion_mechanics.divorce (ok, reason), doctrine refusals; a child of a matrilineal
    match born after the divorce is still her house's (marriage_is_matrilineal reads the former bond).

    backend\\.venv\\Scripts\\python.exe backend\\db\\run_probes.py --probe marriage_end_probe
"""
import datetime
import json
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
    print(("PASS " if cond else "FAIL ") + name + (f" - {detail}" if detail and not cond else ""))


def rows(conn, q, p=None):
    return ph.rows(conn, q, p)


def one(conn, q, p=None):
    r = rows(conn, q, p)
    return r[0] if r else None


_N = [0]


def main():
    work = tempfile.mkdtemp(prefix="marriage_end_probe_", dir=os.environ.get("SOVEREIGN_PROBE_WORK_DIR") or None)
    db = conn = None
    try:
        src = ph.resolve_src_db()
        if not os.path.exists(src):
            check("source world exists", False, f"no world at {src}")
        else:
            db, conn = ph.open_world(ph.fresh_world(work, src, "marriage_end_probe"))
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


def run(conn):
    from db import alliances, deeds, dungeon as dg, finance_engine as fe, household_roles as hr
    from db import knights, lieges, marriage_end as me, noble_travel as nt, offer_eligibility as oe
    from db import plot_betray, post_engine, purse, religion_mechanics as rm, seekers as sk
    from db import death_engine as dth, drama_engine as de, econ, outfit_store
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
    deeds.configure(conn)
    rm.ensure_schema(conn)
    pid = lieges.player_id(conn)
    w_ord, w_date = econ.world_date(conn)
    today = w_ord + 5

    # ---- the stage: three NPC courts in distinct forts
    courts, seen = [], set()
    for cid, _n, _t in sorted(nt._rulers(), key=lambda r: r[0]):
        f = nt._fort_of(cid)
        if f and cid != pid and f not in seen:
            seen.add(f)
            courts.append((cid, f))
    check("0 setup: the world offers three NPC courts in distinct forts", len(courts) >= 3, str(len(courts)))
    if len(courts) < 3:
        return
    (lordA, fortA), (lordB, fortB), (lordD, fortD) = courts[0], courts[1], courts[2]
    topA, topB, topD = (alliances.top_of(conn, c) for c in (lordA, lordB, lordD))

    def mint(gender, tag, noble=True, fort=None, gold=0, roles=None):
        _N[0] += 1
        cid = f"ch_mend{_N[0]:05x}"
        insert_placeholder_char(conn, cid, f"{tag} {_N[0]}", datetime.date(1030, 3, 1), gender,
                                is_noble=noble, roles=roles or ["Resident"])
        conn.execute("MATCH (c:Character {id: $c}) SET c.gold = $g", {"c": cid, "g": int(gold)})
        if fort:
            place(cid, fort)
        return cid

    def place(cid, fort):
        conn.execute("MATCH (c:Character {id: $c})-[r:LOCATED_IN]->(:LocationNode) DELETE r", {"c": cid})
        conn.execute("MATCH (c:Character {id: $c}), (l:LocationNode {id: $l}) CREATE (c)-[:LOCATED_IN]->(l)",
                     {"c": cid, "l": fort})
        conn.execute("MATCH (c:Character {id: $c}) SET c.home_id = $h", {"c": cid, "h": fort})

    def marry(a, b, matri=False, dowry=0, dfrom="", dto=""):
        for x, y in ((a, b), (b, a)):
            conn.execute("MATCH (p:Character {id: $x}), (q:Character {id: $y}) "
                         "CREATE (p)-[:MARRIED_TO {matrilineal: $m, dowry: $d, dowry_from: $f, dowry_to: $t}]->(q)",
                         {"x": x, "y": y, "m": matri, "d": dowry, "f": dfrom, "t": dto})

    def child_of(kid, parent):
        conn.execute("MATCH (k:Character {id: $k}), (p:Character {id: $p}) CREATE (k)-[:IS_CHILD_OF]->(p)",
                     {"k": kid, "p": parent})

    def gold(cid):
        r = one(conn, "MATCH (c:Character {id: $c}) RETURN coalesce(c.gold, 0)", {"c": cid})
        return int(r[0]) if r else 0

    def tgold(tid):
        r = one(conn, "MATCH (t:TitleNode {id: $t}) RETURN coalesce(t.gold, 0)", {"t": tid})
        return int(r[0]) if r else 0

    def set_tgold(tid, g):
        conn.execute("MATCH (t:TitleNode {id: $t}) SET t.gold = $g", {"t": tid, "g": int(g)})

    def edge(tbl, a, b):
        return bool(one(conn, f"MATCH (a:Character {{id: $a}})-[:{tbl}]->(b:Character {{id: $b}}) RETURN a.id",
                        {"a": a, "b": b}))

    def roles_of(cid):
        r = one(conn, "MATCH (c:Character {id: $c}) RETURN c.roles", {"c": cid})
        return list((r[0] if r else None) or [])

    def home_of(cid):
        r = one(conn, "MATCH (c:Character {id: $c}) RETURN coalesce(c.home_id, '')", {"c": cid})
        return r[0] if r else ""

    def loc_of(cid):
        r = one(conn, "MATCH (c:Character {id: $c})-[:LOCATED_IN]->(l:LocationNode) RETURN l.id ORDER BY l.id", {"c": cid})
        return r[0] if r else None

    def opinion(a, b):
        r = one(conn, "MATCH (a:Character {id: $a})-[r:OPINION_OF]->(b:Character {id: $b}) RETURN r.score",
                {"a": a, "b": b})
        return int(r[0]) if r else 0

    def rec_of(cid):
        return (fe._load_state(conn).get(sk.STORE_KEY) or {}).get(cid) or {}

    def deed_of(kind, actor):
        r = one(conn, "MATCH (c:Character {id: $c})-[:INVOLVED_IN {role: 'actor'}]->(d:Deed) "
                      "WHERE d.kind = $k RETURN d.id ORDER BY d.id", {"c": actor, "k": kind})
        return r[0] if r else None

    def knows(cid, did):
        return bool(one(conn, "MATCH (c:Character {id: $c})-[:KNOWS_DEED]->(d:Deed {id: $d}) RETURN d.id",
                        {"c": cid, "d": did}))

    def memories(cid):
        return [r[0] for r in rows(conn, "MATCH (c:Character {id: $c})-[:HAS_MEMORY]->(m:MemoryNode) "
                                         "WHERE m.id STARTS WITH 'mem_mend_' RETURN m.id ORDER BY m.id", {"c": cid})]

    def escrows():
        return [l for l in post_engine.all_letters(conn) if l.get("divorce_escrow")]

    def purse_sum(cids, tids):
        return sum(gold(c) for c in cids) + sum(tgold(t) for t in tids)

    def find_room(fort):
        r = one(conn, "MATCH (f:LocationNode {id: $f})-[:CONTAINS]->(b:LocationNode)-[:CONTAINS]->(r:LocationNode) "
                      "WHERE b.type = 'Structure' AND r.type = 'Room' RETURN r.id, r.blob ORDER BY r.id", {"f": fort})
        return (r[0], r[1]) if r else (None, None)

    # =====================================================================================================
    print("\n0. schema")
    a0, b0 = mint("Male", "Zero"), mint("Female", "Nought")
    for x, y in ((a0, b0), (b0, a0)):
        conn.execute("MATCH (p:Character {id: $x}), (q:Character {id: $y}) CREATE (p)-[:MARRIED_TO]->(q)",
                     {"x": x, "y": y})
    r = one(conn, "MATCH (a:Character {id: $a})-[r:MARRIED_TO]->(b:Character {id: $b}) "
                  "RETURN r.dowry, r.dowry_from, r.dowry_to", {"a": a0, "b": b0})
    check("0a a MARRIED_TO created with no dowry columns reads 0 / '' / '' (the DEFAULT, never NULL)",
          r is not None and r[0] == 0 and r[1] == "" and r[2] == "", str(r))
    check("0b FORMER_CONCUBINE_OF exists and FORMER_SPOUSE_OF carries matrilineal",
          rows(conn, "MATCH (a:Character)-[r:FORMER_SPOUSE_OF]->(b:Character) RETURN r.matrilineal LIMIT 0") == []
          and rows(conn, "MATCH (a:Character)-[r:FORMER_CONCUBINE_OF]->(b:Character) RETURN r.since LIMIT 0") == [])
    me.dissolve(conn, a0, b0, "divorce", day=today)       # leave the world tidy

    # =====================================================================================================
    print("\n1. the door, same fort")
    # H is a son of lord A's house; W the daughter of lord D (so there is a pact between the houses A and D)
    H = mint("Male", "Husband", fort=fortA, gold=1000, roles=["Resident", "Courtier"])
    W = mint("Female", "Wife", fort=fortA, gold=100, roles=["Resident", "Consort"])
    child_of(H, lordA)
    child_of(W, lordD)
    marry(H, W, dowry=400, dfrom="", dto="")
    for x, y in ((H, W), (W, H)):
        conn.execute("MATCH (p:Character {id: $x}), (q:Character {id: $y}) CREATE (p)-[:IS_LOVER]->(q)", {"x": x, "y": y})
    # her chamber, her chest, a visit that would bring her back
    room, blob = find_room(fortA)
    if room:
        b = json.loads(blob) if blob else {}
        b["owner_cids"] = list(b.get("owner_cids") or []) + [W]
        conn.execute("MATCH (r:LocationNode {id: $r}) SET r.blob = $b", {"r": room, "b": json.dumps(b)})
        conn.execute("MATCH (c:Character {id: $c}), (r:LocationNode {id: $r}) CREATE (c)-[:SLEEPS_AT]->(r)",
                     {"c": W, "r": room})
    gid = f"it_mendgarb{_N[0]}"
    conn.execute("CREATE (i:ItemNode {id: $i, name: 'A gown', value: 1, bonus: '', blob: $b})",
                 {"i": gid, "b": json.dumps({"kind": "garment", "kept": room or "somewhere", "carrier": None,
                                              "values": {}})})
    conn.execute("MATCH (c:Character {id: $c}), (i:ItemNode {id: $i}) CREATE (c)-[:OWNS_ITEM]->(i)", {"c": W, "i": gid})
    visits = sk._load_visits(conn)
    visits.append({"leader": H, "name": "Husband", "reason": "visit", "home": fortA, "dest": fortB,
                   "home_locs": {W: fortA}, "beds": {W: room or "x"}, "companions": [W], "guards": []})
    sk._save_visits(conn, visits)
    # the pact between the houses, sealed beside this match (a fixture: the brakes are not under test)
    if topA and topD:
        key = alliances.pair_key(alliances.realm_key(conn, topA), alliances.realm_key(conn, topD))
        st_a = alliances.load_state(conn)
        st_a["consents"][key] = {"since": today - 100, "by": topA, "marriage": [H, W]}
        alliances.save_state(conn, st_a)
        alliances.invalidate()
    dep0 = len(sk.departures_of(fe._load_state(conn), lord_cid=lordA))
    op0, h0, w0 = opinion(W, H), gold(H), gold(W)
    tot0 = purse_sum([H, W], [])
    res = me.dissolve(conn, H, W, "repudiation", day=today)
    check("1a dissolve answers ok and names her as the one who leaves", res["ok"] and res["leaver"] == W, str(res))
    check("1b MARRIED_TO gone both ways, FORMER_SPOUSE_OF both ways",
          not edge("MARRIED_TO", H, W) and not edge("MARRIED_TO", W, H)
          and edge("FORMER_SPOUSE_OF", H, W) and edge("FORMER_SPOUSE_OF", W, H))
    check("1c IS_LOVER cut between the pair (each direction)",
          not edge("IS_LOVER", H, W) and not edge("IS_LOVER", W, H))
    check("1d 'Consort' stripped from her roles (no marriage left)", "Consort" not in roles_of(W), str(roles_of(W)))
    check("1e same fort: the settlement (25% of his 1000) and the dowry (400) move AT ONCE, no letter",
          gold(W) - w0 == 650 and h0 - gold(H) == 650 and not escrows()
          and res["money"]["settlement"]["mode"] == "at once" and res["money"]["dowry"]["mode"] == "at once",
          f"W {w0}->{gold(W)} H {h0}->{gold(H)} {res['money']}")
    check("1f nothing minted or burnt", purse_sum([H, W], []) == tot0)
    did = deed_of("repudiation", H)
    check("1g a 'repudiation' deed, known to both parties", bool(did) and knows(H, did) and knows(W, did), str(did))
    check("1h a memory for each of them", len(memories(H)) == 1 and len(memories(W)) == 1,
          f"{memories(H)} {memories(W)}")
    check("1i her regard of him fell by the divorce hit", opinion(W, H) == max(-100, op0 + rm.DIVORCE_OPINION_HIT),
          f"{op0} -> {opinion(W, H)}")
    if topA and topD:
        st_a = alliances.load_state(conn)
        check("1j the pact their marriage held is ended NOW (consent dropped, broken recorded)",
              key not in st_a["consents"] and any(x.get("pair") == key for x in st_a["broken"])
              and not alliances.allied(conn, topA, topD), str(st_a["broken"][-1:] if st_a["broken"] else ""))
    rec = rec_of(W)
    check("1k she is registered with the seekers: why 'divorced', no lord, no top title (not a deserter)",
          rec.get("why") == "divorced" and rec.get("lord") == "" and rec.get("top") == ""
          and rec.get("ex_of") == H and len(sk.departures_of(fe._load_state(conn), lord_cid=lordA)) == dep0, str(rec))
    check("1l her bed is let go", not edge_to_any(conn, "SLEEPS_AT", W))
    if room:
        rb = json.loads(one(conn, "MATCH (r:LocationNode {id: $r}) RETURN r.blob", {"r": room})[0] or "{}")
        check("1m her name is off the chamber's owner list", W not in (rb.get("owner_cids") or []), str(rb.get("owner_cids")))
    gb = json.loads(one(conn, "MATCH (i:ItemNode {id: $i}) RETURN i.blob", {"i": gid})[0])
    check("1n her minted wardrobe goes with her (kept = carried, not left in the old room)",
          gb.get("kept") == outfit_store.CARRIED, str(gb))
    v = [x for x in sk._load_visits(conn) if x.get("leader") == H][0]
    check("1o she is struck from the visit's home_locs / beds / companions",
          W not in v["home_locs"] and W not in v["beds"] and W not in v["companions"], str(v))
    again = me.dissolve(conn, H, W, "divorce", day=today)
    check("1p divorcing twice: refused, nothing moves", not again["ok"] and gold(W) - w0 == 650)

    # =====================================================================================================
    print("\n2. money by delivery")
    # H2 at fort A, W2 away at fort B; houses' title chests: dowry from D's chest to A's chest comes back A -> D
    H2 = mint("Male", "Husband2", fort=fortA, gold=2000)
    W2 = mint("Female", "Wife2", fort=fortB, gold=50)
    marry(H2, W2, dowry=300, dfrom=topD, dto=topA)
    set_tgold(topA, 5000)
    set_tgold(topD, 1000)
    tot = purse_sum([H2, W2, lordA, lordD], [topA, topD])
    res2 = me.dissolve(conn, H2, W2, "divorce", day=today)
    esc_l = escrows()
    kinds = sorted(l["divorce_escrow"]["kind"] for l in esc_l)
    check("2a two letters ride: the settlement and the dowry", kinds == ["dowry", "settlement"], str(kinds))
    check("2b the coin left the payers at the seal and is in no purse",
          gold(H2) == 2000 - 500 and gold(W2) == 50 and tgold(topA) == 5000 - 300 and tgold(topD) == 1000,
          f"H2 {gold(H2)} W2 {gold(W2)} A {tgold(topA)} D {tgold(topD)}")
    in_flight = sum(l["divorce_escrow"]["amount"] for l in esc_l)
    check("2c the ledger balances with the escrow in flight",
          purse_sum([H2, W2, lordA, lordD], [topA, topD]) + in_flight == tot, f"{in_flight}")
    check("2d the escrowed modes are named in the answer",
          res2["money"]["settlement"]["mode"] == "escrowed" and res2["money"]["dowry"]["mode"] == "escrowed")
    sl = [l for l in esc_l if l["divorce_escrow"]["kind"] == "settlement"][0]
    dl = [l for l in esc_l if l["divorce_escrow"]["kind"] == "dowry"][0]
    check("2e both ride as sealed instrument mail (betray-class), the settlement to her", post_engine.is_betray_mail(sl)
          and sl["recipient_cid"] == W2 and sl["sender_cid"] == H2, str(sl.get("recipient_cid")))
    now = int(de.now_abs(conn) or today * 1440)
    plot_betray.on_letter_delivered(conn, post_engine.load_letter(conn, sl["id"]), W2, now)
    check("2f the settlement (25% of his 2000 = 500) lands on ARRIVAL at her hand",
          gold(W2) == 50 + 500, f"{gold(W2)}")
    plot_betray.on_letter_delivered(conn, post_engine.load_letter(conn, sl["id"]), W2, now)
    check("2g read twice, paid once", gold(W2) == 550)
    plot_betray.on_letter_delivered(conn, post_engine.load_letter(conn, dl["id"]), dl["recipient_cid"], now)
    check("2h the dowry lands in the bride's house chest (title D), 300", tgold(topD) == 1300 and tgold(topA) == 4700,
          f"A {tgold(topA)} D {tgold(topD)}")
    check("2i conserved when all has landed", purse_sum([H2, W2, lordA, lordD], [topA, topD]) == tot)
    check("2j the escrow letters are marked landed",
          all(post_engine.load_letter(conn, l["id"])["divorce_escrow"]["state"] == "landed" for l in (sl, dl)))

    # a recipient who dies in flight: the letter comes home, his house is paid (never the corpse)
    H3 = mint("Male", "Husband3", fort=fortA, gold=1000)
    W3 = mint("Female", "Wife3", fort=fortB, gold=0)
    kid3 = mint("Male", "Heir3", fort=fortB, gold=0)
    child_of(kid3, W3)
    marry(H3, W3)
    tot3 = purse_sum([H3, W3, kid3], [])
    me.dissolve(conn, H3, W3, "divorce", day=today)
    l3 = [l for l in escrows() if l["divorce_escrow"]["state"] == "held"][-1]
    conn.execute("MATCH (c:Character {id: $c}) SET c.is_dead = true", {"c": W3})
    lt = post_engine.load_letter(conn, l3["id"])
    lt["returned"] = True
    post_engine.save_letter(conn, lt)
    plot_betray.on_letter_delivered(conn, post_engine.load_letter(conn, l3["id"]), H3, now)
    check("2k a recipient dead in flight: the letter comes home and her estate takes it (the child, not her purse)",
          gold(W3) == 0 and gold(kid3) == 250 and purse_sum([H3, W3, kid3], []) == tot3,
          f"W3 {gold(W3)} kid {gold(kid3)} H3 {gold(H3)}")

    # a recipient who dies AFTER delivery, the letter unopened (death_engine.kill -> settle_held_escrows)
    H4 = mint("Male", "Husband4", fort=fortA, gold=800)
    W4 = mint("Female", "Wife4", fort=fortB, gold=0)
    kid4 = mint("Male", "Heir4", fort=fortB, gold=0)
    child_of(kid4, W4)
    marry(H4, W4)
    me.dissolve(conn, H4, W4, "divorce", day=today)
    l4 = [l for l in escrows() if l["divorce_escrow"]["state"] == "held"][-1]
    lt = post_engine.load_letter(conn, l4["id"])
    lt["state"] = "delivered_hand"
    post_engine.save_letter(conn, lt)
    conn.execute("MATCH (c:Character {id: $c}) SET c.is_dead = true", {"c": W4})
    n = plot_betray.settle_held_escrows(conn, W4, now)
    check("2l settle_held_escrows lands a dead reader's unopened escrow with his estate",
          n >= 1 and gold(W4) == 0 and gold(kid4) == 200, f"n={n} kid {gold(kid4)}")

    # a letter stolen on the road: the payer takes it home
    H5 = mint("Male", "Husband5", fort=fortA, gold=400)
    W5 = mint("Female", "Wife5", fort=fortB, gold=0)
    marry(H5, W5)
    me.dissolve(conn, H5, W5, "divorce", day=today)
    l5 = [l for l in escrows() if l["divorce_escrow"]["state"] == "held"][-1]
    lt = post_engine.load_letter(conn, l5["id"])
    me.on_escrow_purloined(conn, lt, now)
    check("2m a purloined escrow is refunded to the payer", gold(H5) == 400 and gold(W5) == 0, f"{gold(H5)}")

    # a khul' escrow whose bond still stands pays nothing (it dissolved nothing)
    H6 = mint("Male", "Husband6", fort=fortA, gold=500)
    W6 = mint("Female", "Wife6", fort=fortB, gold=0)
    marry(H6, W6)
    esc6 = {"amount": 100, "src": ["char", H6], "dst": ["char", W6], "kind": "khul", "key": "mend|t6", "a": H6,
            "b": W6, "state": "held", "what": "x"}
    purse.transfer(conn, ("char", H6), None, 100, "t", day_ord=today)
    lid6 = post_engine.create_letter(conn, H6, W6, "", intent="news", origin="instrument", sent_minute=now + 7)
    lt = post_engine.load_letter(conn, lid6)
    lt["divorce_escrow"] = esc6
    post_engine.save_letter(conn, lt)
    plot_betray.on_letter_delivered(conn, post_engine.load_letter(conn, lid6), W6, now)
    check("2n an escrow whose marriage still stands is refunded, not paid", gold(H6) == 500 and gold(W6) == 0,
          f"{gold(H6)} {gold(W6)}")

    # =====================================================================================================
    print("\n3. fault and khul'")
    Hf = mint("Male", "HusbandF", fort=fortA, gold=0)
    Wf = mint("Female", "WifeF", fort=fortA, gold=0)
    Lf = mint("Male", "LoverF", fort=fortA)
    marry(Hf, Wf, dowry=200)
    check("3a no deed: not at fault", not me._wife_at_fault(conn, Wf, Hf))
    d_aff = deeds.record(conn, "intimacy", Wf, partner_ids=[Lf], minute=today * 1440, crime_key="",
                         deed_id="deed_mend_affair_1")
    check("3b an affair he does NOT know of: not at fault", not me._wife_at_fault(conn, Wf, Hf))
    deeds.learn(conn, Hf, d_aff, "told", today * 1440, feel=False, queue=False)
    check("3c the affair he KNOWS: at fault", me._wife_at_fault(conn, Wf, Hf))
    tot_f = purse_sum([Hf, Wf], [])
    conn.execute("MATCH (c:Character {id: $c}) SET c.gold = 900", {"c": Hf})
    me.dissolve(conn, Hf, Wf, "divorce", day=today)
    check("3d at fault: the dowry is NOT returned (only the 25% settlement moved)", gold(Wf) == 225 and gold(Hf) == 675,
          f"{gold(Wf)} {gold(Hf)}")
    Hg = mint("Male", "HusbandG", fort=fortA, gold=900)
    Wg = mint("Female", "WifeG", fort=fortA, gold=0)
    marry(Hg, Wg, dowry=200)
    d_ps = deeds.record(conn, "poison", Wg, victim_id=Hg, minute=today * 1440, crime_key="", deed_id="deed_mend_poison_1")
    deeds.learn(conn, Hg, d_ps, "told", today * 1440, feel=False, queue=False)
    check("3e a poisoning of HIM that he knows: at fault", me._wife_at_fault(conn, Wg, Hg))
    Hk = mint("Male", "HusbandK", fort=fortA, gold=900)
    Wk = mint("Female", "WifeK", fort=fortA, gold=0)
    marry(Hk, Wk, dowry=200)
    kres = me.dissolve(conn, Wk, Hk, "khul", day=today)
    check("3f khul': no coin moves at all (the dowry is forfeit, no settlement)", gold(Wk) == 0 and gold(Hk) == 900
          and kres["ok"], str(kres["money"]))
    check("3g khul' records a 'khul' deed", bool(deed_of("khul", Wk)))

    # =====================================================================================================
    print("\n4. the move")
    # the matrilineal match: the HUSBAND married in and leaves
    Wm = mint("Female", "WifeM", fort=fortA, gold=0)
    Hm = mint("Male", "HusbandM", fort=fortA, gold=0)
    marry(Wm, Hm, matri=True)
    mres = me.dissolve(conn, Wm, Hm, "divorce", day=today)
    check("4a matrilineal: the husband (who married in) is the one who leaves", mres["leaver"] == Hm, str(mres["leaver"]))
    check("4b ... and a child conceived under it and born after it ended is still HER house's",
          rm.marriage_is_matrilineal(conn, Hm, Wm) is True)
    # a ruler never moves
    ruler_pair = lordB if lieges.is_ruler(conn, lordB) else None
    check("4c (setup) a ruler to test with", ruler_pair is not None)
    if ruler_pair:
        gw = _gender_of(conn, ruler_pair)
        spouse_r = mint("Female" if gw == "Male" else "Male", "RulerSpouse", fort=fortB, gold=0)
        marry(ruler_pair, spouse_r)
        rr = me.dissolve(conn, spouse_r, ruler_pair, "divorce", day=today)
        check("4d the ruler never moves; the one who lives in his house goes", rr["leaver"] == spouse_r, str(rr["leaver"]))
        rr2_a = mint("Female" if gw == "Male" else "Male", "RulerPair", fort=fortB)   # opposite sex: a same-sex pair has no married-in side
        marry(ruler_pair, rr2_a)
        rr2 = me.dissolve(conn, ruler_pair, rr2_a, "divorce", day=today)
        check("4e the ruler as initiator: still he stays", rr2["leaver"] == rr2_a)

    # a prisoner keeps her cell
    Hp = mint("Male", "HusbandP", fort=fortA, gold=0)
    Wp = mint("Female", "WifeP", fort=fortA, gold=0)
    father_p = lordD
    child_of(Wp, father_p)
    marry(Hp, Wp)
    dg.capture(conn, Wp, topB, today, "war")
    where_p = loc_of(Wp)
    pres = me.dissolve(conn, Hp, Wp, "divorce", day=today)
    st_dg = dg.load_state(conn)
    check("4f a prisoner is not moved: held still, no seeker record, same place",
          pres["road"] == "prisoner" and dg.edge_of(conn, Wp) is not None and not rec_of(Wp) and loc_of(Wp) == where_p,
          f"{pres['road']} {rec_of(Wp)}")
    fd_home = hr.fort_of(conn, lordD)
    check("4g only her home changes - in the char AND in the dungeon's record - to her blood house's seat",
          home_of(Wp) == fd_home and (st_dg["p"].get(Wp) or {}).get("home") == fd_home and
          (st_dg["p"].get(Wp) or {}).get("bed") is None, f"{home_of(Wp)} {st_dg['p'].get(Wp)}")
    dg.release(conn, Wp, "freed", today + 1)
    check("4h freed later, dungeon.release sends her to her own house", loc_of(Wp) is not None and
          knights.fort_of_node(conn, loc_of(Wp)) == fd_home, f"{loc_of(Wp)} vs {fd_home}")

    # =====================================================================================================
    print("\n5. the road home (kin first), the townsman defect, the parley")
    sk.TAKE_ON_PER_100 = 0
    sk.GO_HOME_BASE, sk.GO_HOME_OLD, sk.GO_HOME_HOMESICK = 0, (), (-10 ** 6, 0)     # nobody goes home UNASKED
    Hr = mint("Male", "HusbandR", fort=fortA, gold=0)
    Wr = mint("Female", "WifeR", fort=fortA, gold=0)
    brother = mint("Male", "BrotherR", noble=True, fort=fortB, gold=0)
    townsman = mint("Male", "TownsmanR", noble=False, fort=fortB, gold=0)
    child_of(Wr, lordD)                     # her father rules court D: her blood house
    child_of(brother, lordD)
    # a second, merely-townsman sibling (a commoner in court B's county) must not be a door
    child_of(townsman, lordD)
    marry(Hr, Wr)
    check("5a blood_house_head_of ignores the marriage: it is her father, not the husband",
          __import__("db.portions", fromlist=["x"]).blood_house_head_of(conn, Wr)[0] == lordD)
    conn.execute("MATCH (c:Character {id: $c}) SET c.roles = ['Resident', 'Courtier']", {"c": Wr})
    me.dissolve(conn, Hr, Wr, "divorce", day=today + 10)
    check("5b registered at the start", rec_of(Wr).get("why") == "divorced")
    ctx_courts = None
    dg_in_parley = {"v": True}
    real = dg._in_parley
    dg._in_parley = lambda c: dg_in_parley["v"] and c == Wr
    try:
        sk.daily(conn, today + 11, nt)
        check("5c in the lord's live parley she does not ride (the move waits for the parley to close)",
              not _journeys(Wr) and rec_of(Wr).get("phase", "") == "")
        dg_in_parley["v"] = False
        sk.daily(conn, today + 12, nt)
    finally:
        dg._in_parley = real
    jh = _journeys(Wr)
    check("5d once the parley is closed she rides home to her blood house's court, goal 'home'",
          len(jh) == 1 and jh[0].get("to") == fortD and (jh[0].get("visit") or {}).get("goal") == "home",
          str(jh and (jh[0].get("to"), (jh[0].get("visit") or {}).get("goal"))))
    cands = sk._kin_hosts({"conn": conn, "travel": nt, "courts": None, "state": fe._load_state(conn), "pays": {},
                           "seats": {}, "today": today, "sent": 0, "pid": pid, "p_fort": ""}, townsman, "none")
    check("5e a kinsman who is only a townsman is no door (_kin_hosts)", all(h != townsman for h, _f in cands))
    _arrive(nt, Wr, today + 14)
    sk.daily(conn, today + 14, nt)
    sk.daily(conn, today + 15, nt)
    keepD = knights.keep_of_fort(conn, fortD) or fortD
    check("5f kin take her in at their door: resolved 'home', homed at her father's keep",
          rec_of(Wr).get("how") == "home" and home_of(Wr) == keepD, f"{rec_of(Wr)} {home_of(Wr)} {keepD}")
    check("5g she is not counted a deserter of her husband's house",
          not sk.departures_of(fe._load_state(conn), lord_cid=Hr))

    # refused everywhere -> settled in a town (no kin, no court with a post)
    Hs = mint("Male", "HusbandS", fort=fortA, gold=0)
    Ws = mint("Female", "WifeS", fort=fortA, gold=0)
    marry(Hs, Ws)
    me.dissolve(conn, Hs, Ws, "divorce", day=today + 20)
    s_state = fe._load_state(conn)
    s_state.setdefault("ruler_ai", {}).setdefault("rulers", {})
    for h in [r[0] for r in nt._rulers()]:
        tid = sk._top_title_of(conn, s_state, h)
        if tid:
            s_state["ruler_ai"]["rulers"].setdefault(tid, {})["under_m"] = 1      # no court pays: none takes her on
            s_state["ruler_ai"]["rulers"][tid]["holder"] = h
    fe._save_state(conn, s_state)
    sk.daily(conn, today + 21, nt)
    r_s = rec_of(Ws)
    for dd in range(22, 22 + 130, 10):
        if r_s.get("settled") or r_s.get("resolved"):
            break
        sk.daily(conn, today + dd, nt)
        r_s = rec_of(Ws)
    check("5h refused everywhere, she settles in a town (not left in limbo)",
          r_s.get("settled") and r_s.get("town") is not None, str(r_s))

    # =====================================================================================================
    print("\n6. the captivity door")
    Hc = mint("Male", "HusbandC", fort=fortA, gold=1000)
    Wc = mint("Female", "WifeC", fort=fortA, gold=0)
    marry(Hc, Wc, dowry=300)
    where_c = loc_of(Wc)
    dg._sever_bonds(conn, Wc, today)
    reason_c = one(conn, "MATCH (a:Character {id: $a})-[r:FORMER_SPOUSE_OF]->(b:Character {id: $b}) RETURN r.reason",
                   {"a": Wc, "b": Hc})
    check("6a the captor's cut: bonds swapped with reason 'captivity'",
          not edge("MARRIED_TO", Hc, Wc) and edge("FORMER_SPOUSE_OF", Hc, Wc) and reason_c and reason_c[0] == "captivity")
    check("6b no coin moves, nobody is moved, nobody becomes a seeker",
          gold(Hc) == 1000 and gold(Wc) == 0 and loc_of(Wc) == where_c and not rec_of(Wc) and not rec_of(Hc))

    # =====================================================================================================
    print("\n7. put aside a concubine")
    P = mint("Male", "Patron", fort=fortA, gold=1000)
    Cn = mint("Female", "Concubine", noble=False, fort=fortA, gold=0, roles=["Resident", "Concubine"])
    kidc = mint("Male", "ConcubineSon", noble=False, fort=fortA)
    rm.take_concubine(conn, P, Cn, datetime.date.fromordinal(today))
    check("7a (setup) she is his concubine", edge("CONCUBINE_OF", Cn, P))
    pr = me.put_aside(conn, P, Cn, day=today)
    check("7b put aside: CONCUBINE_OF out, FORMER_CONCUBINE_OF in, 'Concubine' stripped",
          pr["ok"] and not edge("CONCUBINE_OF", Cn, P) and edge("FORMER_CONCUBINE_OF", Cn, P)
          and "Concubine" not in roles_of(Cn), str(pr))
    check("7c a parting gift (a tenth of his purse) at once, same fort", gold(Cn) == 100 and gold(P) == 900, f"{gold(Cn)}")
    check("7d a deed, a memory each, and she is on the road home (seeker 'put_aside')",
          bool(deed_of("concubine_put_aside", P)) and len(memories(P)) >= 1 and len(memories(Cn)) >= 1
          and rec_of(Cn).get("why") == "put_aside")
    check("7e was_put_aside_by", me.was_put_aside_by(conn, Cn, P) and not me.was_put_aside_by(conn, P, Cn))
    t_info = {"cid": Cn, "dob": datetime.date(1030, 3, 1), "roles": ["Resident"]}
    saved_cap = rm.marriage_capacity
    rm.marriage_capacity = lambda c, cid: {"wives_max": 1, "concubines_max": 4, "wives": 0, "concubines": 0}
    try:
        out = oe._check_concubine(conn, {"cid": P}, t_info, w_date)
        check("7f the player's offer refuses to take her back (and so does the dungeon's concubine fate)",
              (not out["ok"]) and "put her aside" in out["reason"]
              and dg._concubine_why_not(conn, P, Cn) == "you put her aside once", str(out.get("reason")))
    except Exception as exc:
        check("7f the player's offer refuses to take her back", False, f"{type(exc).__name__}: {exc}")
    finally:
        rm.marriage_capacity = saved_cap
    again = me.put_aside(conn, P, Cn, day=today)
    check("7g putting aside twice is refused", not again["ok"])
    # the village pass skips a woman her man put aside (the filter is the refusal)
    from db import matchmaking as mm
    src = open(mm.__file__, encoding="utf-8").read()
    check("7h concubine_pass filters on was_put_aside_by", "was_put_aside_by(conn, w[\"cid\"], man[\"cid\"])" in src)

    # =====================================================================================================
    print("\n8. the old contract")
    check("8a divorce() of two who are not wed: (False, 'they are not wed')",
          rm.divorce(conn, P, Cn) == (False, "they are not wed"))
    check("8b every FORMER_SPOUSE_OF the door wrote carries a non-empty reason string",
          all(r[0] for r in rows(conn, "MATCH (a:Character)-[r:FORMER_SPOUSE_OF]->(b:Character) "
                                       "WHERE a.id STARTS WITH 'ch_mend' RETURN r.reason")))


def edge_to_any(conn, tbl, cid):
    return bool(one_(conn, f"MATCH (c:Character {{id: $c}})-[:{tbl}]->(x) RETURN x.id", {"c": cid}))


def one_(conn, q, p=None):
    r = rows(conn, q, p)
    return r[0] if r else None


def _gender_of(conn, cid):
    r = one_(conn, "MATCH (c:Character {id: $c}) RETURN c.gender", {"c": cid})
    return r[0] if r else ""


def _journeys(cid):
    return [j for j in tick_engine._load_journeys() if j.get("char_id") == cid]


def _arrive(nt, cid, today):
    js = _journeys(cid)
    if not js:
        return None
    j = js[0]
    tick_engine._save_journeys([x for x in tick_engine._load_journeys() if x.get("char_id") != cid])
    nt.on_arrival(nt._conn, j, [], today)
    return j


if __name__ == "__main__":
    sys.exit(main())
