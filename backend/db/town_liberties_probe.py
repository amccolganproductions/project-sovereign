"""
town_liberties_probe.py - A TOWN'S LIBERTIES (Living Towns, db/town_liberties.py).

Offline, on a COPY of the world (no server; the model is off):
    backend\\.venv\\Scripts\\python.exe backend\\db\\run_probes.py --probe town_liberties_probe

The cast is FIXTURES in the lord's seat county (villages, one town), so the probe holds on any world.

  A  the store and its defaults: an UNDEALT place plays as it always did (market and the free choice
     of its reeve; the fair for a Town or a City, none for a village; no farm); the dealing is a
     stable function of the id and of the kind, written on the settlement's own blob, idempotent
  B  THE MARKET: a dealt place without the charter has no market day (the Towns book says so too);
     granting it gives the place its weekly day
  C  THE FAIR: a village has none until it is granted one; it asks for the market first; a town
     keeps its fair by old custom; granting writes three days in summer and the strangers' roll
  D  FREE ELECTION: with it the town chooses as ever (HEADS moves at once); without it nothing moves
     until the lord names - the letter asks him to, the card says so, confirming names the proposed
     man (kind 'lord'), naming another or keeping the old head moves what he says, a lapse leaves
     the sitting head, NO overruling is recorded; an empty office is filled at once, kind 'lord'
  E  THE FARM: farm_due / resolve - the farmer pays his fixed farm, the others share the rest by
     weight, the month's sum is carried to the penny; a REAL month run is conserved to the penny and
     the lord's bill moves by (farm - the share the farmer would have borne)
  F  THE PETITION BY RULE: a place that is prosperous, able to pay and lacking a liberty asks for ONE
     (the existing petition: kind liberty, a held letter, the card with the offer in its ask); a poor
     place, one that cannot pay, one whose die says no, one refused within the year asks nothing;
     the day pass deals the county and mints at most one a pass, never twice in the gap
  G  GRANT / REFUSE: the offer is gathered from the notables' purses into the lord's chest, to the
     penny (coin conserved), the charter is on the blob; a second answer finds it gone; refusal moves
     no coin, is remembered (the date, the year's rest) and lowers the town's regard; the Towns book
     line says how the liberty is held (custom, charter and its price, refused, asked)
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

import copy  # noqa: E402
import datetime  # noqa: E402
import json  # noqa: E402

PASSED, FAILED = [], []


def check(name, cond, detail=""):
    (PASSED if cond else FAILED).append(name)
    print(("PASS " if cond else "FAIL ") + name + (f" - {detail}" if detail and not cond else ""),
          flush=True)


def rows(conn, q, p=None):
    res = conn.execute(q, p or {})
    out = []
    while res.has_next():
        out.append(res.get_next())
    return out


YEAR = 1066


def _end():
    print(f"\n{len(PASSED)} passed, {len(FAILED)} failed")
    if FAILED:
        print("FAILED:", FAILED)
    sys.exit(1 if FAILED else 0)


def main_():
    import main as m
    from db import (bearer, clergy_gen, deeds, feasts, finance_engine as fe, matters,
                    petitions, post_engine as pe, purse, render_ride, reeve_choosing as rch, reeves,
                    schedule_model as sm, town_fair, town_liberties as tl, towns_book)
    from db.placeholder_generator import generate_dob, insert_placeholder_char
    from db.probe_fixtures import create_full

    conn = m.conn
    rr = render_ride
    pid = matters.player_id(conn)
    if not pid:
        print("SKIP: no player on this world")
        return _end()
    county = render_ride.seat_county(conn, pid)
    if not county:
        print("SKIP: the player has no seat county on this world")
        return _end()
    top = feasts.house_of(conn, pid).get("top") or ""
    if not top:
        print("SKIP: the player holds no title to charter under")
        return _end()
    M = rch.michaelmas_ord(YEAR)
    D0 = datetime.date(YEAR, 3, 10).toordinal()

    def set_day(d_ord, minute=480):
        conn.execute("MATCH (g:GameState) SET g.current_date = $d, g.current_time = $t",
                     {"d": datetime.date.fromordinal(int(d_ord)), "t": int(minute)})
        matters.bump_epoch()

    def model_off(flag):
        os.environ["SOVEREIGN_NO_LLM"] = "1" if flag else "0"

    def reset_stores():
        ms = matters.load_matters_state(conn)
        ms["reeve_choices"] = {}
        ms["bearer"] = {}
        ms["matter_post"] = {}
        ms["petitions"] = []
        ms.pop("petition_rest", None)
        ms.pop(tl._STATE_GAP, None)
        matters.save_matters_state(conn, ms)
        matters.bump_epoch()

    def gold(cid):
        r = rows(conn, "MATCH (c:Character {id: $c}) RETURN coalesce(c.gold, 0)", {"c": cid})
        return int(r[0][0]) if r else 0

    def set_gold(cid, g):
        conn.execute("MATCH (c:Character {id: $c}) SET c.gold = $g", {"c": cid, "g": int(g)})

    def chest():
        return purse.balance(conn, (purse.TITLE, top))

    def opinion(a, b):
        r = rows(conn, "MATCH (x:Character {id: $a})-[r:OPINION_OF]->(y:Character {id: $b}) "
                       "RETURN r.score", {"a": a, "b": b})
        return int(r[0][0]) if r else 0

    # ------------------------------------------------------------------ the fixtures
    def mk_soul(cid, name, age, anchor, placeholder=True, g=0):
        insert_placeholder_char(conn, cid, name, generate_dob(age, datetime.date.fromordinal(D0)),
                                "Male", is_noble=False, roles=["Resident"])
        conn.execute("MATCH (c:Character {id: $c}) SET c.is_placeholder = $p, c.gold = $g",
                     {"c": cid, "p": bool(placeholder), "g": int(g)})
        clergy_gen._locate(conn, cid, anchor)
        return cid

    def mk_struct(sid, bid, w):
        create_full(conn, "LocationNode", {"id": bid, "name": f"House {bid}", "type": "Structure",
                                           "width": float(w), "height": float(w),
                                           "blob": json.dumps({"charter_category": "Residential"})})
        conn.execute("MATCH (s:LocationNode {id: $s}), (b:LocationNode {id: $b}) "
                     "CREATE (s)-[:CONTAINS]->(b)", {"s": sid, "b": bid})

    FIX = {}

    def mk_place(tag, kind="Village", souls=0, soul_gold=0, candidates=True, since=None, sid=None):
        sid = sid or f"tl_{tag}"
        if kind == "Village":
            create_full(conn, "LocationNode", {"id": sid, "name": f"Libertyby {tag}", "type": "Village",
                                               "blob": "{}"})
        else:
            create_full(conn, "LocationNode", {"id": sid, "name": f"Libertyby {tag}", "type": "Settlement",
                                               "blob": json.dumps({"kind": kind})})
        conn.execute("MATCH (co:LocationNode {id: $c}), (v:LocationNode {id: $v}) "
                     "CREATE (co)-[:CONTAINS]->(v)", {"c": county, "v": sid})
        mk_struct(sid, f"{sid}_hc", 30)
        head = reeves.ensure_reeve(conn, sid)
        if since is not None:
            conn.execute("MATCH (c:Character {id: $c})-[h:HEADS]->(l:LocationNode {id: $l}) "
                         "SET h.since_day = $d", {"c": head, "l": sid, "d": int(since)})
        set_gold(head, soul_gold)
        a = b = ""
        if candidates:
            mk_struct(sid, f"{sid}_ha", 20)
            mk_struct(sid, f"{sid}_hb", 10)
            a = mk_soul(f"tlc_{tag}_a", f"Alfred of {tag}", 41, f"{sid}_ha", g=soul_gold)
            b = mk_soul(f"tlc_{tag}_b", f"Bertram of {tag}", 38, f"{sid}_hb", g=soul_gold)
        extra = []
        for i in range(souls):
            extra.append(mk_soul(f"tlc_{tag}_x{i}", f"Edmund {i} of {tag}", 30 + i, f"{sid}_ha", g=soul_gold))
        FIX[tag] = {"sid": sid, "head": head, "a": a, "b": b, "extra": extra}
        return FIX[tag]

    def stamp(sid, keys):
        """Write the place's liberties by hand (a dealt place holding exactly `keys`)."""
        def mut(blob, kind):
            blob["liberties"] = {k: {"day": 0, "by": "custom", "sum_d": 0, "farm_d": 0} for k in keys}
        tl._write(conn, sid, mut)

    def days(sid, n=14):
        return [k for k in range(n) if sm._is_market_day(sid, datetime.date.fromordinal(D0 + k))]

    set_day(D0)
    reeves.ensure_reeves(conn)
    reset_stores()
    tl.reset_memo()
    model_off(False)

    # ============================================================ A: the store and its defaults
    print("\n--- A: the store and its defaults ---")
    vil = mk_place("old", "Village")
    twn = mk_place("oldtown", "Town")
    cty = mk_place("oldcity", "City")
    check("A.1 an UNDEALT village holds the market and the free election, no fair, no farm (old rules)",
          tl.held(conn, vil["sid"], "market") and tl.held(conn, vil["sid"], "election")
          and not tl.held(conn, vil["sid"], "fair") and not tl.held(conn, vil["sid"], "farm")
          and not tl.dealt(conn, vil["sid"]))
    check("A.2 ...an undealt Town or City holds the fair too",
          tl.held(conn, twn["sid"], "fair") and tl.held(conn, cty["sid"], "fair")
          and tl.kind_of(conn, twn["sid"]) == "Town" and tl.kind_of(conn, cty["sid"]) == "City")
    check("A.3 ...and an undealt place keeps its market day (two in the fortnight)",
          len(days(vil["sid"])) == 2, str(days(vil["sid"])))
    check("A.4 a node that is no town or village holds nothing", not tl.held(conn, county, "market"))
    sample = [f"tl_sample_{i}" for i in range(200)]
    cities = {tuple(tl.dealt_for(s, "City")) for s in sample}
    towns_ = [tl.dealt_for(s, "Town") for s in sample]
    vills = [tl.dealt_for(s, "Village") for s in sample]
    check("A.5 the dealing is by kind and a stable hash: a City holds all three; a Town the market and "
          "the fair and the election in 4 of 10 to 8 of 10; a Village the market and the election "
          "in a part of them, no fair",
          cities == {("market", "fair", "election")}
          and all("market" in t and "fair" in t for t in towns_)
          and 0.4 <= sum("election" in t for t in towns_) / 200 <= 0.8
          and 0.2 <= sum("market" in v for v in vills) / 200 <= 0.7
          and 0.2 <= sum("election" in v for v in vills) / 200 <= 0.6
          and not any("fair" in v or "farm" in v for v in vills)
          and tl.dealt_for("tl_sample_7", "Village") == tl.dealt_for("tl_sample_7", "Village"))
    ok_deal = tl.deal(conn, vil["sid"])
    blob = clergy_gen._blob(rows(conn, "MATCH (l:LocationNode {id: $i}) RETURN l.blob", {"i": vil["sid"]})[0][0])
    check("A.6 dealing writes the place's own blob (one store), once",
          ok_deal and isinstance(blob.get("liberties"), dict)
          and set(blob["liberties"]) == set(tl.dealt_for(vil["sid"], "Village"))
          and tl.dealt(conn, vil["sid"]) and not tl.deal(conn, vil["sid"]), str(blob))
    tl.reset_memo()
    check("A.7 ...and it survives a forgetting of the memo (read back from the blob)",
          tl.dealt(conn, vil["sid"]) and set(tl.held_keys(conn, vil["sid"]))
          == set(tl.dealt_for(vil["sid"], "Village")))

    # ============================================================ B: the market
    print("\n--- B: the market ---")
    mv = mk_place("nomarket", "Village")
    stamp(mv["sid"], ["election"])
    tl.ensure_synced(conn)
    check("B.1 a dealt village WITHOUT the market charter has no market day at all",
          days(mv["sid"]) == [] and tl.market_lacking(mv["sid"]))
    today_d = datetime.date.fromordinal(D0)
    check("B.2 ...and the Towns book's market line is empty for it (and set for a village that has one)",
          towns_book._market(mv["sid"], today_d) is None and towns_book._market(vil["sid"], today_d) is not None)
    from db import street_crowd
    buds = {k: street_crowd.budget(conn, mv["sid"], datetime.date.fromordinal(D0 + k)) for k in range(14)}
    check("B.3 the street's budget has no market-day boost on any day of the fortnight",
          len(set(buds.values())) == 1, str(buds))
    pre = tl.grant(conn, mv["sid"], "market", D0, by="charter", sum_d=600)
    check("B.4 granting the market gives the village its weekly day (the weekday is its own hash)",
          pre and len(days(mv["sid"])) == 2 and not tl.market_lacking(mv["sid"])
          and tl.held(conn, mv["sid"], "market") and tl.held(conn, mv["sid"], "election"),
          str(days(mv["sid"])))
    buds2 = {k: street_crowd.budget(conn, mv["sid"], datetime.date.fromordinal(D0 + k)) for k in range(14)}
    check("B.4b ...and its street swells on that day (the market-day boost)",
          len(set(buds2.values())) == 2 and all(buds2[k] > min(buds2.values()) for k in days(mv["sid"])),
          str(buds2))
    check("B.5 ...the blob carries the charter (day, by, price)",
          tl.entry(conn, mv["sid"], "market") == {"day": D0, "by": "charter", "sum_d": 600, "farm_d": 0})
    check("B.6 granting what the place holds already writes nothing",
          not tl.grant(conn, mv["sid"], "market", D0 + 5))
    # an undealt village granted a liberty is written out WHOLE: what it held by custom stays held
    uv = mk_place("undealt_grant", "Village")
    tl.grant(conn, uv["sid"], "fair", D0, by="charter", sum_d=0)
    check("B.7 granting to an undealt place writes out what it held by custom as well",
          tl.held(conn, uv["sid"], "market") and tl.held(conn, uv["sid"], "election")
          and tl.held(conn, uv["sid"], "fair") and tl.dealt(conn, uv["sid"]))

    # ============================================================ C: the fair
    print("\n--- C: the fair ---")
    fv = mk_place("nofair", "Village")
    stamp(fv["sid"], ["market", "election"])
    check("C.1 a village has no fair: no dates, no fair day (a Town by old custom has three)",
          town_fair.fair_dates(conn, fv["sid"], YEAR) == []
          and len(town_fair.fair_dates(conn, twn["sid"], YEAR)) == 3)
    fs = town_fair.fair_start(fv["sid"], YEAR)
    check("C.2 ...not even on the day it would start", town_fair.fair_index(conn, fv["sid"], fs) is None)
    t_no = tl.terms(conn, mv["sid"], "fair", pid)
    nm = mk_place("fairless_nomarket", "Village")
    stamp(nm["sid"], ["election"])
    t_nm = tl.terms(conn, nm["sid"], "fair", pid)
    check("C.3 a place without a market cannot be granted a fair",
          not t_nm["ok"] and "market" in t_nm["reason"].lower(), str(t_nm))
    stamp(fv["sid"], ["market", "election"])
    tl.grant(conn, fv["sid"], "fair", D0, by="charter", sum_d=960)
    ds = town_fair.fair_dates(conn, fv["sid"], YEAR)
    check("C.4 granted, the village has three days of fair in the summer, and the day memo is forgotten",
          len(ds) == 3 and ds[0].month in (6, 7, 8) and town_fair.fair_index(conn, fv["sid"], ds[1]) == 1
          and town_fair.fair_on(conn, fv["sid"], ds[0]), str(ds))
    stamp(fv["sid"], ["market"])       # take it away again by hand: the fair goes with the charter
    check("C.5 ...and the fair is nothing but the charter (stamped away, no dates)",
          town_fair.fair_dates(conn, fv["sid"], YEAR) == [])

    # ============================================================ D: free election
    print("\n--- D: free election ---")
    set_day(M)
    model_off(False)
    reset_stores()

    k2, other = 0, None
    while other is None and k2 < 800:
        k2 += 1
        if rch._h01(f"reeve_long|tl_longb{k2}|{YEAR}") < rch.LONG_CHANGE_P:
            other = f"tl_longb{k2}"
    long_named = mk_place("longnamed", "Village", since=M - 8 * 365, sid=other)
    # the free one must roll "change" too: pick ids by the roll (the suffix changes the hash, so redo)
    k3 = 0
    free_sid = None
    while free_sid is None and k3 < 800:
        k3 += 1
        if rch._h01(f"reeve_long|tl_longc{k3}|{YEAR}") < rch.LONG_CHANGE_P:
            free_sid = f"tl_longc{k3}"
    long_free2 = mk_place("longfree2", "Village", since=M - 8 * 365, sid=free_sid)
    stamp(long_free2["sid"], ["market", "election"])
    stamp(long_named["sid"], ["market"])
    rc = rch.load(conn)
    ok1 = rch.choose_place(conn, pid, long_free2["sid"], "Libertyby longfree2", M, rc)
    e1 = rc.get(long_free2["sid"]) or {}

    def head_row(sid):
        r = rows(conn, "MATCH (c:Character)-[h:HEADS]->(l:LocationNode {id: $l}) "
                       "RETURN c.id, coalesce(h.kind, ''), coalesce(h.since_day, 0) "
                       "ORDER BY coalesce(h.since_day, 0) DESC, c.id", {"l": sid})
        return r[0] if r else ("", "", 0)

    check("D.1 WITH the liberty the town chooses as ever: a head long in office is changed at once "
          "(HEADS moved, kind 'reeve')",
          ok1 and e1.get("kind") == "new" and e1.get("why") == "long" and not e1.get("lord_names")
          and head_row(long_free2["sid"])[0] == long_free2["a"] and head_row(long_free2["sid"])[1] == "reeve",
          f"{e1} {head_row(long_free2['sid'])}")
    old_head = long_named["head"]
    ok2 = rch.choose_place(conn, pid, long_named["sid"], "Libertyby longnamed", M, rc)
    e2 = rc.get(long_named["sid"]) or {}
    check("D.2 WITHOUT it nothing moves: the entry says the lord names, pending, the sitting head "
          "stays where he is",
          ok2 and e2.get("lord_names") and e2.get("pending") and e2.get("kind") == "new"
          and e2.get("chosen") == long_named["a"] and head_row(long_named["sid"])[0] == old_head
          and head_row(long_named["sid"])[1] != "lord", f"{e2} {head_row(long_named['sid'])}")
    lets = {l["id"]: l for l in pe.all_letters(conn)}
    let2 = lets.get(e2.get("letter_id"))
    facts2 = " ".join(((let2 or {}).get("draft") or {}).get("facts") or [])
    check("D.3 the Michaelmas letter asks the lord to name (a held letter from the town's choice, "
          "its facts say the town holds no charter and the old head holds the office meanwhile)",
          let2 is not None and "holds no charter" in facts2 and "Until the lord names" in facts2
          and let2["sender_cid"] == long_named["a"], facts2[:300])
    cp = rch.card_parts(conn, pid, long_named["sid"], e2)
    check("D.4 the card says so: 'Name him' / 'Name another', and an unanswered card leaves the "
          "office as it is",
          cp and cp.get("confirm_label") == "Name him" and cp.get("overrule_label") == "Name another"
          and "holds no charter" in cp["lede"] and "stays as it is" in cp.get("cost", "")
          and any(c["id"] == old_head for c in cp["choices"]), str(cp and (cp["line"], cp["lede"])))
    mid2 = rch.matter_id(long_named["sid"], YEAR)
    bearer.release(conn, mid2)
    card = next((x for x in matters.build(conn, pid, write=False, light=True)[0] if x["id"] == mid2), None)
    labels = {v["id"]: v["label"] for v in (card or {}).get("verbs", [])}
    check("D.5 the docket card carries those labels on the existing verbs",
          bool(card) and labels.get("confirm_reeve") == "Name him" and labels.get("overrule_reeve") == "Name another",
          str(labels))
    n_over_0 = rows(conn, "MATCH (d:Deed) WHERE d.kind = 'overrule_choice' RETURN count(d)")[0][0]
    r = rch.answer(conn, pid, {"ref": {"sid": long_named["sid"], "year": YEAR}}, "confirm_reeve", {})
    hr = head_row(long_named["sid"])
    check("D.6 confirming NAMES the proposed man: HEADS moves to him, kind 'lord'; no overruling deed",
          r["ok"] and hr[0] == long_named["a"] and hr[1] == "lord"
          and rch.load(conn)[long_named["sid"]]["state"] == "confirmed"
          and rows(conn, "MATCH (d:Deed) WHERE d.kind = 'overrule_choice' RETURN count(d)")[0][0] == n_over_0
          and "name" in r["lines"][0].lower(), f"{r} {hr}")
    check("D.7 a second answer finds it settled",
          not rch.answer(conn, pid, {"ref": {"sid": long_named["sid"], "year": YEAR}}, "confirm_reeve", {})["ok"])

    # naming another, and keeping the old head
    def make_named(tag, sid_roll_prefix):
        kk, sid_ = 0, None
        while sid_ is None and kk < 900:
            kk += 1
            if rch._h01(f"reeve_long|{sid_roll_prefix}{kk}|{YEAR}") < rch.LONG_CHANGE_P:
                sid_ = f"{sid_roll_prefix}{kk}"
        pl = mk_place(tag, "Village", since=M - 8 * 365, sid=sid_)
        stamp(pl["sid"], ["market"])
        rc_ = rch.load(conn)
        rch.choose_place(conn, pid, pl["sid"], f"Libertyby {tag}", M, rc_)
        return pl, rc_[pl["sid"]]
    pn, en = make_named("namesother", "tl_nb")
    r = rch.answer(conn, pid, {"ref": {"sid": pn["sid"], "year": YEAR}}, "overrule_reeve",
                   {"choice": pn["b"]})
    hr = head_row(pn["sid"])
    check("D.8 naming ANOTHER of the place moves HEADS to him (kind 'lord'); no deed",
          r["ok"] and hr[0] == pn["b"] and hr[1] == "lord"
          and rows(conn, "MATCH (d:Deed) WHERE d.kind = 'overrule_choice' RETURN count(d)")[0][0] == n_over_0,
          f"{r} {hr}")
    pk, ek = make_named("keepsold", "tl_nc")
    r = rch.answer(conn, pid, {"ref": {"sid": pk["sid"], "year": YEAR}}, "overrule_reeve",
                   {"choice": pk["head"]})
    check("D.9 keeping the OLD head changes nothing in HEADS (he never left)",
          r["ok"] and head_row(pk["sid"])[0] == pk["head"] and head_row(pk["sid"])[1] != "lord"
          and rch.load(conn)[pk["sid"]]["state"] == "overruled", f"{r} {head_row(pk['sid'])}")
    pl_, el_ = make_named("lapses", "tl_nd")
    rc_l = rch.load(conn)
    rch.lapse_open(conn, rc_l, M + rch.DUE_DAYS + 1)
    check("D.10 an unanswered asking LAPSES and the sitting head stays",
          rc_l[pl_["sid"]]["state"] == "lapsed" and head_row(pl_["sid"])[0] == pl_["head"])
    # an empty office is filled at once by the steward
    ev = mk_place("emptyoffice", "Village")
    stamp(ev["sid"], ["market"])
    conn.execute("MATCH (:Character)-[h:HEADS]->(l:LocationNode {id: $l}) DELETE h", {"l": ev["sid"]})
    rc_e = rch.load(conn)
    rch.choose_place(conn, pid, ev["sid"], "Libertyby emptyoffice", M, rc_e)
    ee = rc_e[ev["sid"]]
    hr = head_row(ev["sid"])
    check("D.11 an EMPTY office is filled at once, kind 'lord' (the render must have a carrier), not "
          "pending; the lord may confirm or name another",
          ee.get("lord_names") and not ee.get("pending") and ee["why"] == "vacant"
          and hr[0] == ee["chosen"] and hr[1] == "lord"
          and "steward set" in rch.card_parts(conn, pid, ev["sid"], ee)["line"], f"{ee} {hr}")
    r = rch.answer(conn, pid, {"ref": {"sid": ev["sid"], "year": YEAR}}, "overrule_reeve",
                   {"choice": ev["b"] if ee["chosen"] != ev["b"] else ev["a"]})
    check("D.12 ...naming another moves HEADS again (kind 'lord')",
          r["ok"] and head_row(ev["sid"])[0] != ee["chosen"] and head_row(ev["sid"])[1] == "lord", str(r))
    # an UNDEALT place still chooses (the old behaviour whole)
    ud = mk_place("undealtchoice", "Village", since=M - 8 * 365,
                  sid=next(f"tl_ne{i}" for i in range(1, 900)
                           if rch._h01(f"reeve_long|tl_ne{i}|{YEAR}") < rch.LONG_CHANGE_P))
    rc_u = rch.load(conn)
    rch.choose_place(conn, pid, ud["sid"], "Libertyby undealtchoice", M, rc_u)
    check("D.13 an undealt place chooses as it always did (no lord_names)",
          not rc_u[ud["sid"]].get("lord_names") and head_row(ud["sid"])[1] == "reeve")

    # ============================================================ E: the farm
    print("\n--- E: the farm ---")
    base_pl = {"county": county, "lord": pid, "principal": 0,
               "towns": [{"sid": "p0", "name": "P0", "style": "Reeve", "head": "", "head_name": "",
                          "w": 6.0, "honest": True, "outlaw": "", "farm_m": 0},
                         {"sid": "p1", "name": "P1", "style": "Reeve", "head": "", "head_name": "",
                          "w": 3.0, "honest": True, "outlaw": "", "farm_m": 0},
                         {"sid": "p2", "name": "P2", "style": "Reeve", "head": "", "head_name": "",
                          "w": 1.0, "honest": True, "outlaw": "", "farm_m": 0}]}
    pl0 = copy.deepcopy(base_pl)
    check("E.1 nobody farms: the bill is returned whole and resolve splits by weight",
          rr.farm_due(pl0, 10000) == 10000 and pl0["farm_adjust_d"] == 0)
    r0 = rr.resolve(copy.deepcopy(base_pl), {}, {}, 10000, D0, "1066-03")
    check("E.2 ...(6000 / 3000 / 1000)", [r0["towns"][s]["share_d"] for s in ("p0", "p1", "p2")]
          == [6000, 3000, 1000])
    plf = copy.deepcopy(base_pl)
    plf["towns"][1]["farm_m"] = 2000          # p1 farms at 2000 a month; would have borne 3000
    due = rr.farm_due(plf, 10000)
    check("E.3 a farmer's bill: the folk are asked 10000 - 3000 + 2000 = 9000 (the lord's receipt "
          "moves by the difference, through the folk's purses)",
          due == 9000 and plf["farm_adjust_d"] == -1000, f"{due} {plf.get('farm_adjust_d')}")
    rf = rr.resolve(copy.deepcopy(plf), {}, {}, due, D0, "1066-03")
    sh = {s: rf["towns"][s]["share_d"] for s in ("p0", "p1", "p2")}
    check("E.4 resolve: the farmer pays exactly his farm, the others share the rest by weight, the "
          "sum is the month's to the penny, nothing lost to robbery here",
          sh["p1"] == 2000 and sh["p0"] + sh["p2"] == 7000 and sh["p0"] == 6000 and sh["p2"] == 1000
          and sum(sh.values()) == due and rf["delivered_d"] == due, str(sh))
    plb = copy.deepcopy(base_pl)
    plb["towns"][1]["farm_m"] = 5000          # a farm bigger than the month brought
    rb = rr.resolve(copy.deepcopy(plb), {}, {}, 1000, D0, "1066-03")
    shb = {s: rb["towns"][s]["share_d"] for s in ("p0", "p1", "p2")}
    check("E.5 a poor month: the farmer pays what the month brought and no more; the sum still holds",
          sum(shb.values()) == 1000 and shb["p1"] == 1000, str(shb))
    pla = copy.deepcopy(base_pl)
    for t in pla["towns"]:
        t["farm_m"] = 1000
    ra = rr.resolve(copy.deepcopy(pla), {}, {}, 3500, D0, "1066-03")
    check("E.6 every place farming: the rounding rides with the seat, the sum holds",
          sum(v["share_d"] for v in ra["towns"].values()) == 3500, str({s: v["share_d"] for s, v in ra["towns"].items()}))
    check("E.7 the monthly farm is a twelfth of the year's, read off the blob",
          tl.farm_month_of_blob({"liberties": {"farm": {"farm_d": 24000}}}) == 2000
          and tl.farm_month_of_blob({"liberties": {}}) == 0 and tl.farm_month_of_blob({}) == 0)

    # a REAL month, conserved: the farm on a seat-county place, no robbery, no graft
    from db import council_intel, econ, finance_audit as aud, finance_sweep as fsw, soul_spend as ss
    from db import finance_model as fm
    titles, lieges, demesne = fe._bulk_world(conn)
    ptid = next((tid for tid, t in sorted(titles.items())
                 if t.get("is_player") and (demesne.get(tid) or {}).get("county") == county), None)
    if ptid is None:
        print("SKIP the real-month check: no player title in the seat county on this world")
    else:
        farm_sid = next((s for s, _n, st in rch.places(conn, pid)
                         if s.startswith("tl_") is False and st == "Village"), None)
        if farm_sid is None:
            farm_sid = next((s for s, _n, _st in rch.places(conn, pid) if not s.startswith("tl_")), None)
        cap = {"src": 0, "exit": 0, "render_of": None, "fd": []}
        orig_mm, orig_tr, orig_fd = fsw.month_modules, purse.transfer, render_ride.farm_due

        def _mm(conn_, fe_, state_, title_list, render_of, *a, **k):
            cap["render_of"] = render_of
            return orig_mm(conn_, fe_, state_, title_list, render_of, *a, **k)

        def _tr(conn_, src, dst, pence, why, **kw):
            moved = orig_tr(conn_, src, dst, pence, why, **kw)
            if moved and src is None and dst is not None:
                cap["src"] += int(moved)
            if moved and dst is None and src is not None:
                cap["exit"] += int(moved)
            return moved

        def _fd(pl, due_):
            out_ = orig_fd(pl, due_)
            cap["fd"].append((int(due_), int(out_), copy.deepcopy(pl.get("towns")), pl.get("farm_adjust_d")))
            return out_

        def world_coin(est):
            from db import purse as _pu, strongbox as _sb     # (cases C2b-2: savings kept in strongboxes are coin)
            return (int(rows(conn, "MATCH (c:Character) RETURN sum(coalesce(c.gold, 0))")[0][0])
                    + sum(_pu.balance(conn, (_pu.BOX, c_)) for c_ in _sb.box_owners(conn))
                    + int(rows(conn, "MATCH (t:TitleNode) RETURN sum(coalesce(t.gold, 0))")[0][0])
                    + sum(int(c.get("folk_d") or 0) + int(c.get("church_d") or 0)
                          for c in (est.get("counties") or {}).values())
                    + sum(int(((json.loads(b) or {}).get("shop") or {}).get("till") or 0)
                          for (b,) in rows(conn, 'MATCH (l:LocationNode) WHERE l.blob CONTAINS \'"till"\' RETURN l.blob')))
        orig_seat_blob = json.loads(rows(conn, "MATCH (l:LocationNode {id: $i}) RETURN l.blob", {"i": county})[0][0] or "{}")
        orig_ss_off = ss.OFF
        try:
            ss.OFF = True
            fe.ensure_schema(conn)
            fe.ensure_money_scale(conn)
            if not econ.load(conn).get("counties"):
                from db import world_doctors as wd
                wd._mig_econ_seed(conn)
            conn.execute("MATCH (l:LocationNode {id: $i}) SET l.blob = $b",
                         {"i": county, "b": json.dumps(dict(orig_seat_blob, wealth_mult=1.0, banditry=0, corruption=0))})
            w_ord, w_date = econ.world_date(conn)
            day_cur = datetime.date(w_date.year + 2, 1, 1)
            est = econ.load(conn)
            econ.ensure_seeded(conn, est, today_ord=w_ord, d=w_date)
            st = fe._load_state(conn)
            st.setdefault("unrest", {})[ptid] = 0
            est["counties"][county]["folk_d"] = max(int(est["counties"][county].get("folk_d") or 0), 80_000)
            # the farm: a place of the seat county farms at a twelfth of 600 pence a month
            if farm_sid:
                tl.grant(conn, farm_sid, "farm", D0, by="charter", sum_d=0, farm_d=600 * 12)
            fsw.month_modules, purse.transfer, render_ride.farm_due = _mm, _tr, _fd
            w0 = world_coin(est)
            fe._run_month(conn, day_cur, day_cur.toordinal(), [], st, econ=est)
            w1 = world_coin(est)
        finally:
            fsw.month_modules, purse.transfer, render_ride.farm_due = orig_mm, orig_tr, orig_fd
            ss.OFF = orig_ss_off
            conn.execute("MATCH (l:LocationNode {id: $i}) SET l.blob = $b",
                         {"i": county, "b": json.dumps(orig_seat_blob)})
        ro = (cap["render_of"] or {}).get(ptid) or {}
        ride = ro.get("ride") or {}
        mine = int(ro.get("mine_d") or 0)
        farm_town = (ride.get("towns") or {}).get(farm_sid) or {}
        fd = cap["fd"][-1] if cap["fd"] else (0, 0, [], 0)
        farmer = next((t for t in fd[2] if t["sid"] == farm_sid), {})
        total_w = sum(t["w"] for t in fd[2]) or 1.0
        normal = int(fd[0] * farmer.get("w", 0) / total_w)
        check("E.8 a REAL month: the plan carried the farm (farm_m = a twelfth of the year's), and the "
              "bill the folk were asked for is the weighted render minus the farmer's share plus his farm",
              farmer.get("farm_m") == 600 and fd[1] == max(0, fd[0] - normal + 600)
              and int(ro.get("due_d") or 0) == fd[1], f"{farmer.get('farm_m')} {fd[:2]} normal={normal} due={ro.get('due_d')}")
        check("E.9 ...the farmer's share on the render ride is exactly his farm (600), robbery off",
              int(farm_town.get("share_d") or -1) == 600 and int(ride.get("robbed_d") or 0) == 0,
              str(farm_town))
        check("E.10 ...and the world's coin is conserved through the month (the farm moves coin only "
              "through the folk's purses): after = before + the month's known mints - known burns",
              (w1 - w0) - mine - cap["src"] + cap["exit"] == 0,
              f"resid={(w1 - w0) - mine - cap['src'] + cap['exit']} w {w0}->{w1} mine={mine} "
              f"src={cap['src']} exit={cap['exit']}")
        check("E.11 ...the lord's receipt: with no robbery and no skim the ride delivered everything it "
              "carried, and it carried what the folk paid plus the mine's share",
              int(ride.get("delivered_d") or -1) == int(ride.get("carried_d") or -2)
              and int(ride.get("carried_d") or -2) == int(ro.get("paid_d") or 0) + mine
              or int(ride.get("carried_d") or -2) == int(ro.get("due_d") or 0) - int(ro.get("short_d") or 0) + mine,
              str({k: ride.get(k) for k in ("carried_d", "delivered_d", "robbed_d", "skim_d")}) + str(
                  {k: ro.get(k) for k in ("paid_d", "due_d", "short_d", "mine_d")}))
        if farm_sid:
            tl.reset_memo()

    # ============================================================ F: the petition by rule
    print("\n--- F: the petition by rule ---")
    set_day(D0)
    reset_stores()
    tl.reset_memo()
    rich = mk_place("rich", "Village", souls=3, soul_gold=500)
    stamp(rich["sid"], ["market"])                         # lacks the free election: it will ask for it
    poor = mk_place("poor", "Village", souls=3, soul_gold=2)
    stamp(poor["sid"], ["market"])
    broke = mk_place("broke", "Village", souls=3, soul_gold=70)   # prosperous by the mean, cannot pay
    stamp(broke["sid"], ["market"])
    pr_rich, pr_poor, pr_broke = (tl.prosperity(conn, x["sid"]) for x in (rich, poor, broke))
    check("F.1 prosperity: the rich place passes the means test, the poor one does not",
          tl.is_prosperous(pr_rich) and not tl.is_prosperous(pr_poor), f"{pr_rich} {pr_poor}")
    real_h = tl._h01
    tl._h01 = lambda key: 0.0 if str(key).startswith("libask|") else real_h(key)
    try:
        asked_poor = tl.ask_by_rule(conn, pid, poor["sid"], "Libertyby poor", D0, poor["head"])
        asked_broke = tl.ask_by_rule(conn, pid, broke["sid"], "Libertyby broke", D0, broke["head"])
        rec = tl.ask_by_rule(conn, pid, rich["sid"], "Libertyby rich", D0, rich["head"])
        tl._h01 = lambda key: 0.99 if str(key).startswith("libask|") else real_h(key)
        quiet = tl.ask_by_rule(conn, pid, rich["sid"], "Libertyby rich", D0 + 1, rich["head"])
    finally:
        tl._h01 = real_h
    check("F.2 a poor place asks nothing; a place whose notables cannot cover the offer asks nothing",
          asked_poor is None and asked_broke is None,
          f"{asked_poor} {asked_broke} {pr_broke}")
    check("F.3 the rich place asks the lord for the free choice of its reeve (the one it lacks): "
          "the existing petition, kind liberty, from its head, with the town's offer in the ask",
          bool(rec) and rec["kind"] == "liberty" and rec["liberty"] == "election" and rec["sid"] == rich["sid"]
          and rec["cid"] == rich["head"] and rec["sum_d"] == 720 and "offers" in rec["ask"]
          and "reeve" in rec["ask"], str(rec))
    check("F.4 ...and a die that says no asks nothing", quiet is None)
    check("F.5 the petition is held on the head's letter (kind liberty is a letter petition), "
          "the letter's facts carry the ask with the offer",
          bool(rec) and bool(rec.get("letter")) and bearer.is_held(conn, rec["id"]) and (
              lambda lt: lt is not None and any("offers" in f for f in (lt.get("draft") or {}).get("facts") or []))(
              pe.load_letter(conn, rec["letter"])), str(rec and rec.get("letter")))
    check("F.5b ...and the town's true reason (it lacks the liberty; the lord names its head), so the "
          "letter's 'why' is not invented (live smoke 11-12)",
          bool(rec) and (lambda lt: lt is not None and any(
              f.startswith("The reason:") and "names the" in f and "would choose its own" in f
              for f in (lt.get("draft") or {}).get("facts") or []))(pe.load_letter(conn, rec["letter"])),
          str(rec and (pe.load_letter(conn, rec["letter"]) or {}).get("draft")))
    bearer.release(conn, rec["id"])
    card = next((x for x in matters.build(conn, pid, write=False, light=True)[0] if x["id"] == rec["id"]), None)
    check("F.6 read, the card is on the docket: grant / refuse, the offer in its line",
          bool(card) and "offers" in card["line"]
          and {"grant", "refuse"} <= {v["id"] for v in card.get("verbs", [])}, str(card and card["line"]))
    dup = tl.open_liberty_petitions(conn)
    check("F.7 one open liberty petition from the place", len(dup) == 1 and dup[0]["sid"] == rich["sid"])

    # the wanted order, the refusal rest
    tl.note_refusal(conn, rich["sid"], "election", D0)
    check("F.8 a refused liberty is not asked again within a year; the next wanted is the fair "
          "(a village holding the market may ask for one)",
          tl._wanted(conn, rich["sid"], D0 + 30) == "fair"
          and tl._wanted(conn, rich["sid"], D0 + tl.REFUSAL_REST_DAYS + 1) == "election")
    stamp(rich["sid"], ["market", "election", "fair"])
    check("F.9 the farm is asked last: only by a place holding the market and the election, and it "
          "needs a render to reckon on (the farm offer is 0 until a ride has been struck)",
          tl._wanted(conn, rich["sid"], D0) in ("farm", "")
          and tl.farm_offer_d(conn, rich["sid"]) == 0)

    # the day pass: dealing and the gap
    reset_stores()
    stamp(rich["sid"], ["market"])
    tl.reset_memo()
    tl._h01 = lambda key: 0.0 if str(key).startswith("libask|") else real_h(key)
    try:
        n1 = tl.daily_pass(conn, D0)
        n1b = tl.daily_pass(conn, D0)
        n2 = tl.daily_pass(conn, D0 + tl.ASK_GAP_DAYS + 1)
    finally:
        tl._h01 = real_h
    listed = [s for s, _n, _t in rch.places(conn, pid)]
    check("F.10 the day pass deals the seat county once (every listed place is dealt) and mints at "
          "most ONE petition in the gap; a second pass in the gap mints none",
          all(tl.dealt(conn, s) for s in listed) and n1 <= 1 and n1b == 0 and n2 <= 1
          and len(tl.open_liberty_petitions(conn)) <= tl.OPEN_MAX,
          f"n1={n1} n1b={n1b} n2={n2} open={len(tl.open_liberty_petitions(conn))}")

    # ============================================================ G: grant and refuse
    print("\n--- G: grant and refuse ---")
    reset_stores()
    tl.reset_memo()
    g1 = mk_place("grantme", "Village", souls=4, soul_gold=500)
    stamp(g1["sid"], ["market"])
    written = [mk_soul(f"tlw_{i}", f"Wystan {i}", 45, f"{g1['sid']}_ha", placeholder=False, g=0) for i in range(3)]
    tl._h01 = lambda key: 0.0 if str(key).startswith("libask|") else real_h(key)
    try:
        rec = tl.ask_by_rule(conn, pid, g1["sid"], "Libertyby grantme", D0, g1["head"])
    finally:
        tl._h01 = real_h
    souls = [g1["head"], g1["a"], g1["b"]] + g1["extra"]
    before_souls = sum(gold(c) for c in souls)
    before_chest = chest()
    op_before = {c: opinion(c, pid) for c in written}
    ans = petitions.answer(conn, pid, rec["id"], "grant")
    after_souls = sum(gold(c) for c in souls)
    paid = before_souls - after_souls
    check("G.1 granting: ok, the charter is on the blob (day, by, price), the town holds the liberty",
          ans["ok"] and tl.held(conn, g1["sid"], "election") and tl.entry(conn, g1["sid"], "election")
          == {"day": int(matters._today(conn)), "by": "charter", "sum_d": 720, "farm_d": 0}, str(ans))
    check("G.2 COIN CONSERVED: the notables paid exactly the offer (720) and the lord's chest "
          "received exactly that, to the penny",
          paid == 720 and chest() - before_chest == 720, f"paid={paid} chest+={chest() - before_chest}")
    check("G.3 no notable gave more than a share of his purse (PURSE_SHARE); the poorer kept theirs",
          all(gold(c) >= 500 * (1 - tl.PURSE_SHARE) - 1 for c in souls))
    check("G.4 the town's written souls think the better of him",
          all(opinion(c, pid) - op_before[c] == tl.TOWN_REGARD_GRANT for c in written)
          and tl.TOWN_REGARD_SOULS >= len(written), str({c: opinion(c, pid) - op_before[c] for c in written}))
    check("G.5 a second answer finds the petition gone and pays nothing twice",
          (not petitions.answer(conn, pid, rec["id"], "grant")["ok"]) and chest() - before_chest == 720)
    check("G.6 the answer's line is the lord's own: 'You grant ...'",
          "grant" in ans["lines"][0].lower() and "Libertyby grantme" in ans["lines"][0], str(ans["lines"]))
    bl = {x["key"]: x for x in tl.book_lines(conn, g1["sid"], D0, YEAR)}
    check("G.7 the Towns book line: held, granted on a date, for the price",
          bl["election"]["held"] and "granted" in bl["election"]["note"] and "for" in bl["election"]["note"]
          and bl["market"]["held"] and bl["market"]["note"] == "by old custom" and not bl["farm"]["held"],
          str(bl))
    bv = towns_book.view(conn, pid)
    pv = next((p for p in bv["places"] if p["id"] == g1["sid"]), None)
    check("G.8 ...and the book's view carries the lines for the place",
          pv is not None and [x["key"] for x in pv["liberties"]] == list(tl.KEYS), str(pv and pv.get("liberties")))

    # refusal
    reset_stores()
    r1 = mk_place("refuseme", "Village", souls=4, soul_gold=500)
    stamp(r1["sid"], ["market"])
    wr = [mk_soul(f"tlr_{i}", f"Wilfrid {i}", 45, f"{r1['sid']}_ha", placeholder=False, g=0) for i in range(3)]
    tl._h01 = lambda key: 0.0 if str(key).startswith("libask|") else real_h(key)
    try:
        rec_r = tl.ask_by_rule(conn, pid, r1["sid"], "Libertyby refuseme", D0, r1["head"])
    finally:
        tl._h01 = real_h
    souls_r = [r1["head"], r1["a"], r1["b"]] + r1["extra"]
    s0, c0 = sum(gold(c) for c in souls_r), chest()
    o0 = {c: opinion(c, pid) for c in wr}
    ho0 = opinion(r1["head"], pid)
    ans_r = petitions.answer(conn, pid, rec_r["id"], "refuse")
    check("G.9 refusing: ok, no coin moves, the liberty is not held",
          ans_r["ok"] and sum(gold(c) for c in souls_r) == s0 and chest() == c0
          and not tl.held(conn, r1["sid"], "election"), str(ans_r))
    check("G.10 ...the town REMEMBERS: the date is on the blob, the petitioner's and the written "
          "souls' regard fall, and the place does not ask again for a year",
          tl.refused_day(conn, r1["sid"], "election") == int(matters._today(conn))
          and opinion(r1["head"], pid) < ho0
          and all(opinion(c, pid) - o0[c] == tl.TOWN_REGARD_REFUSE for c in wr)
          and tl._wanted(conn, r1["sid"], D0) != "election", f"{tl.refused_day(conn, r1['sid'], 'election')}")
    bl = {x["key"]: x for x in tl.book_lines(conn, r1["sid"], D0, YEAR)}
    check("G.11 the Towns book says it was refused, with the date",
          not bl["election"]["held"] and bl["election"]["note"].startswith("refused"), str(bl["election"]))
    # an offer the town can no longer cover: the petition no longer stands, nothing is half-paid
    reset_stores()
    z = mk_place("cantpay", "Village", souls=4, soul_gold=500)
    stamp(z["sid"], ["market"])
    tl._h01 = lambda key: 0.0 if str(key).startswith("libask|") else real_h(key)
    try:
        rec_z = tl.ask_by_rule(conn, pid, z["sid"], "Libertyby cantpay", D0, z["head"])
    finally:
        tl._h01 = real_h
    for c in [z["head"], z["a"], z["b"]] + z["extra"]:
        set_gold(c, 3)
    c1 = chest()
    ans_z = petitions.answer(conn, pid, rec_z["id"], "grant")
    check("G.12 a town that can no longer pay: the grant fails with a reason, no coin moves, the "
          "charter is not written",
          not ans_z["ok"] and chest() == c1 and not tl.held(conn, z["sid"], "election"), str(ans_z))
    # the farm by petition (the farm IS the offer): needs a known share
    reset_stores()
    fz = mk_place("farmer", "Village", souls=4, soul_gold=500)
    stamp(fz["sid"], ["market", "election", "fair"])
    st_ = fe._load_state(conn)
    saved_rides = st_.get("render_rides")
    st_["render_rides"] = {"mkey": "1066-02", "county": county, "day": D0,
                           "towns": {fz["sid"]: {"name": "Libertyby farmer", "style": "Reeve",
                                                  "head": fz["head"], "share_d": 300, "robbed_d": 0,
                                                  "skim_d": 0, "delivered_d": 300, "outlaw": ""}}}
    fe._save_state(conn, st_)
    try:
        check("G.13 the farm offered is a twelvemonth of the last share at a tenth over (300 x 12 x 1.1)",
              tl.farm_offer_d(conn, fz["sid"]) == 3960, str(tl.farm_offer_d(conn, fz["sid"])))
        tl._h01 = lambda key: 0.0 if str(key).startswith("libask|") else real_h(key)
        try:
            rec_f = tl.ask_by_rule(conn, pid, fz["sid"], "Libertyby farmer", D0, fz["head"])
        finally:
            tl._h01 = real_h
        check("G.14 a prosperous place with the market and the election asks for the farm; the ask "
              "states the yearly farm; granting writes farm_d and costs the notables nothing",
              bool(rec_f) and rec_f["liberty"] == "farm" and rec_f["farm_d"] == 3960 and "3960" not in rec_f["ask"]
              and "a yearly farm" in rec_f["ask"], str(rec_f))
        s_f = sum(gold(c) for c in [fz["head"], fz["a"], fz["b"]] + fz["extra"])
        c_f = chest()
        ans_f = petitions.answer(conn, pid, rec_f["id"], "grant")
        check("G.15 the farm is granted: farm_d on the blob (3960 a year, 330 a month), no coin moved by the grant",
              ans_f["ok"] and tl.farm_year_d(conn, fz["sid"]) == 3960
              and tl.farm_month_of_blob(clergy_gen._blob(rows(conn, "MATCH (l:LocationNode {id: $i}) RETURN l.blob",
                                                              {"i": fz["sid"]})[0][0])) == 330
              and chest() == c_f and sum(gold(c) for c in [fz["head"], fz["a"], fz["b"]] + fz["extra"]) == s_f,
              str(ans_f))
    finally:
        st_ = fe._load_state(conn)
        if saved_rides is None:
            st_.pop("render_rides", None)
        else:
            st_["render_rides"] = saved_rides
        fe._save_state(conn, st_)

    # regency: a child lord's regent does not charter a town away
    from db import regency_rule
    check("G.16 a regent does not grant a liberty for a child lord (the charter waits for his majority)",
          "liberty" in regency_rule.EXCLUDED_PETITION_KINDS and "liberty" in petitions._ward_excluded())
    return _end()


if __name__ == "__main__":
    main_()
