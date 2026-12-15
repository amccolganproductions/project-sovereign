"""Offline probe for VISITS follow-up A (user 11-05): backend/db/visits.py,
noble_travel.py, arrivals.py, herald.py. On a COPY of a world:

    backend/.venv/Scripts/python.exe backend/db/run_probes.py --probe visits2_probe

  1  COMMONER guests: a soul with no title and no noble house (visits.is_commoner)
     is offered only kin / friendship / summons; the lord's summons of the man who
     lives under him is a near-certain yes (an ill man is not); he rides ALONE or
     with his own household (spouse, children under 14), tier 0, never a guard; his
     table is a commoner's, below a count's; he is a village road away from the lord
     of his own county (not 'one roof'); asking to visit a commoner of a village is
     refused 'no_keep' (UI words), one who lives in a castle is not.
  2  KIN in another lord's castle: the visit names the castle's lord; his regard
     can refuse the guest his roof (a decline whose data line says so; a refused
     guest never rides in anyway), a friendly lord does not; the castle lord's
     house, not the kin's, pays the table; the quote for the stay is his purse.
  3  UNANNOUNCED visits: the share constant and its keyed dice; a visit record
     agreed and started the same day with a 1-3 day stay and a plain reason; no
     letter, no instrument; toward the player's seat hidden until it arrives, at
     most one in 30 days; the arrival cry carries a DATA flag (herald), the court
     arrival and the steward's word carry it; the ledger records it and the verdict
     forgives a thin table more.
"""
import datetime
import inspect
import os
import shutil
import sys
import tempfile

HERE = os.path.dirname(os.path.abspath(__file__))
BACKEND_DIR = os.path.dirname(HERE)
if BACKEND_DIR not in sys.path:
    sys.path.insert(0, BACKEND_DIR)

os.environ.setdefault("SOVEREIGN_NO_LLM", "1")

try:
    import kuzu_stmt_cache
    kuzu_stmt_cache.install()
except Exception:
    pass

import kuzu  # noqa: E402
import tick_engine  # noqa: E402
from db import (arrivals, diplomacy, drama_engine, feasts, guests, herald,  # noqa: E402
                knights, noble_travel, purse, visits, war_engine, world_paths)

PASSED = 0
FAILED = 0


def check(label, cond, detail=""):
    global PASSED, FAILED
    if cond:
        PASSED += 1
        print(f"  PASS: {label}")
    else:
        FAILED += 1
        msg = f"  FAIL: {label}"
        if detail:
            msg += f" ({detail})"
        print(msg)


def _open_copy():
    src = (
        os.environ.get("SOVEREIGN_PROBE_SRC_DB")
        or os.environ.get("SOVEREIGN_PROBE_WORLD")
        or (os.path.join(os.environ["SOVEREIGN_WORLD_DIR"], "world.kuzu")
            if os.environ.get("SOVEREIGN_WORLD_DIR") else "")
        or world_paths.db_file()
    )
    work_root = os.environ.get("SOVEREIGN_PROBE_WORK_DIR") or tempfile.mkdtemp(
        prefix="visits2_probe_")
    os.makedirs(work_root, exist_ok=True)
    dst_dir = os.path.join(work_root, "world_copy")
    if os.path.exists(dst_dir):
        shutil.rmtree(dst_dir)
    os.makedirs(dst_dir, exist_ok=True)
    if os.path.isdir(src):
        shutil.copytree(src, dst_dir, dirs_exist_ok=True)
        db_path = os.path.join(dst_dir, "world.kuzu")
    else:
        db_path = os.path.join(dst_dir, "world.kuzu")
        shutil.copy2(src, db_path)
        if os.path.exists(src + ".wal"):
            shutil.copy2(src + ".wal", db_path + ".wal")
    db = kuzu.Database(db_path)
    conn = kuzu.Connection(db)
    return db, conn, work_root


def _one(conn, q, params=None):
    res = conn.execute(q, params or {})
    return res.get_next() if res.has_next() else None


def _rows(conn, q, params=None):
    res = conn.execute(q, params or {})
    out = []
    while res.has_next():
        out.append(res.get_next())
    return out


def _set_day(conn, d, minute=480):
    conn.execute("MATCH (g:GameState) SET g.current_date = $d, g.current_time = $t",
                 {"d": datetime.date.fromordinal(int(d)), "t": int(minute)})


def _journey(vid):
    for j in tick_engine._load_journeys():
        if j.get("visit_id") == vid:
            return j
    return None


def _row(vid):
    for r in noble_travel._load_visits():
        if r.get("visit_id") == vid:
            return r
    return None


def main():
    db, conn, _work = _open_copy()
    try:
        locations = {}
        tick_engine.configure(conn, None, lambda: locations)
        knights._ensure_home_col(conn)
        guests._ensure_noble_travel(conn)
        war_engine.ensure_schema(conn)
        visits.ensure_schema(conn)
        diplomacy.ensure_schema(conn)
        # the weekly lane to the lord is not under test (a real letter)
        visits.npc_propose_to_lord = lambda *a, **k: None

        pid = visits.player_id(conn)
        check("player exists", bool(pid))
        host_fort = visits.host_fort_of(conn, pid)
        today0 = guests._today_ord(conn)
        cnt = {"n": 0}

        def op(a, b):
            return visits._opinion(conn, a, b)

        def set_op(a, b, n):
            cur = op(a, b)
            if n != cur:
                drama_engine._bump_edge(conn, a, b, "OPINION_OF", n - cur)

        def chest(cid):
            return int(feasts.chest_of(conn, feasts.house_of(conn, cid)))

        def fund(cid, pence):
            h = feasts.house_of(conn, cid)
            cnt["n"] += 1
            purse.transfer(conn, None, h["pool"][0], pence, "probe fund", partial=True,
                           key=f"probe_fund2|{cid}|{cnt['n']}")

        def far_day():
            cnt["n"] += 1
            return today0 + 40 * cnt["n"]

        ctx = war_engine.WarContext(conn, today0)
        del ctx
        # distant rulers with a road, as the other visit probes cast them
        rulers = []
        for cid, in _rows(conn, "MATCH (c:Character)-[:HOLDS_TITLE]->(t:TitleNode) "
                                "WHERE c.id <> $p AND coalesce(c.is_dead, false) = false "
                                "AND t.tier IN ['Count', 'Duke', 'King'] "
                                "RETURN DISTINCT c.id ORDER BY c.id", {"p": pid}):
            f = guests._fort_of_char(conn, cid)
            if not f or guests._normalize_fort(conn, f) == host_fort:
                continue
            if guests._is_captive(conn, cid) or guests._in_field(conn, cid):
                continue
            if guests._at_war_with(conn, pid, cid):
                continue
            if visits.host_fort_of(conn, cid) == host_fort:
                continue
            rulers.append(cid)
        check("fixture: at least 6 free rulers", len(rulers) >= 6, f"n={len(rulers)}")
        from db import household_generator as hg
        for c in rulers[:8]:
            try:
                hg.ensure_castle_household(conn, noble_travel._fort_of(c))
            except Exception as exc:
                print(f"  (note: could not staff {c}: {exc})")

        # ==================================================================
        # 1. COMMONER guests
        # ==================================================================
        print("1. commoner guests")
        check("a ruler is no commoner", not visits.is_commoner(conn, rulers[0]))
        check("the player is no commoner", not visits.is_commoner(conn, pid))
        noble_nonruler = None
        for cid, in _rows(conn, "MATCH (c:Character) WHERE coalesce(c.is_dead, false) = false "
                                "AND coalesce(c.is_noble, false) = true AND c.id <> $p "
                                "RETURN c.id ORDER BY c.id", {"p": pid}):
            if cid not in rulers:
                noble_nonruler = cid
                break
        if noble_nonruler:
            check("a soul of a noble house is no commoner",
                  not visits.is_commoner(conn, noble_nonruler))

        def commoner_ok(cid):
            if not visits.is_commoner(conn, cid):
                return None
            if visits.lives_in_keep(conn, cid):
                return None
            age = visits._age(conn, cid)
            if age is None or age < 18 or age > 60:
                return None
            if guests._is_captive(conn, cid) or guests._in_field(conn, cid):
                return None
            ill, _old = guests._char_health_and_age(conn, cid)
            if ill:
                return None
            lord = visits.own_lord_of(conn, cid)
            if not lord or guests._is_dead_or_missing(conn, lord):
                return None
            hf = visits.host_fort_of(conn, lord)
            home = visits.home_place(conn, cid)
            if not hf or not home or home == hf:
                return None
            return lord

        cv, lord1 = None, None
        pool = [r[0] for r in _rows(
            conn, "MATCH (c:Character)-[:LOCATED_IN]->(l:LocationNode) "
                  "WHERE coalesce(c.is_dead, false) = false AND l.type IN ['Village', 'Settlement'] "
                  "AND coalesce(c.is_noble, false) = false RETURN c.id ORDER BY c.id")]
        seen = 0
        fallback = None
        for cid in pool:
            seen += 1
            if seen > 600:
                break
            lord = commoner_ok(cid)
            if not lord:
                continue
            if lord == pid:
                cv, lord1 = cid, lord
                break
            if fallback is None and not guests._is_captive(conn, lord) \
                    and not guests._in_field(conn, lord):
                fallback = (cid, lord)
        if cv is None and fallback:
            cv, lord1 = fallback
        check("fixture: a commoner of a village or town who lives under a lord", cv is not None)
        if cv is None:
            return
        print(f"  (commoner {cv[:8]} lives under {'the player' if lord1 == pid else lord1[:8]})")
        # a second village commoner who is never sent for: the 'no keep' checks use him
        # (a guest who sleeps in a lord's guest chamber lives under that roof for the stay)
        cv2 = next((c for c in pool if c != cv and visits.is_commoner(conn, c)
                    and not visits.lives_in_keep(conn, c)
                    and not guests._is_dead_or_missing(conn, c)), None)
        check("fixture: a second village commoner", cv2 is not None)
        check("the commoner is a commoner, in no keep", visits.is_commoner(conn, cv)
              and not visits.lives_in_keep(conn, cv))
        lord_fort = visits.host_fort_of(conn, lord1)
        check("his home is a place of his own, not the lord's keep (a road to the hall)",
              visits.home_place(conn, cv) not in ("", lord_fort),
              f"home={visits.home_place(conn, cv)} lord_fort={lord_fort}")
        check("a village road to the hall is at least a day", visits._road(conn, cv, lord_fort) >= 1)
        check("the lord he lives under is found", visits.own_lord_of(conn, cv) == lord1)

        # -- purposes
        for p in ("courtship", "alliance", "homage", "feast", "counsel", "condolence", "betrothal"):
            check(f"purpose '{p}' is not offered to a commoner",
                  not visits.purpose_allowed(conn, cv, lord1, lord1, p))
        check("purpose 'friendship' is offered", visits.purpose_allowed(conn, cv, lord1, lord1, "friendship"))
        check("purpose 'summons' is offered to his own lord",
              visits.purpose_allowed(conn, cv, lord1, lord1, "summons"))
        other_ruler = next((r for r in rulers if r != lord1), None)
        check("... but not to someone else's lord",
              not visits.purpose_allowed(conn, cv, other_ruler, other_ruler, "summons"))
        check("... and never for a noble guest",
              not visits.purpose_allowed(conn, rulers[0], pid, pid, "summons"))
        check("'summons' is a visit purpose with its words",
              "summons" in visits.PURPOSES and "summons" in visits.PURPOSE_LABELS
              and "summons" in visits.PURPOSE_WHY)
        if lord1 == pid:
            opt = visits.options(conn, pid, cv)["modes"]["invite"]
            ids = {p["id"] for p in opt["purposes"]}
            check("the composer offers the lord friendship and a summons, no courtship",
                  {"friendship", "summons"} <= ids and "courtship" not in ids
                  and "alliance" not in ids, str(ids))
            check("... and the invite is possible (not 'one roof')", opt["ok"], str(opt))

        # -- the answer: a bidden man comes
        day = far_day()
        _set_day(conn, day)
        arrive = day + 12
        ok, code = visits.check_proposal(conn, cv, lord1, lord1, arrive, 3, "summons")
        check("the lord may summon him (check_proposal)", ok, f"code={code}")
        yes = 0
        for i in range(10):
            vid_i = visits.create(conn, cv, lord1, "summons", arrive, 3, "host")
            r = visits.npc_answer(conn, vid_i)
            if r and r["answer"] == "yes":
                yes += 1
            visits.cancel(conn, vid_i)
        check("a summons from his own lord is a near-certain yes (>= 9 of 10)", yes >= 9, f"yes={yes}")
        vsum = visits.create(conn, cv, lord1, "summons", arrive, 3, "host")
        p, notes = visits._willingness(conn, visits.get(conn, vsum), cv)
        check("... willingness 0.9+ with the reason 'bidden by his lord'",
              p >= 0.9 and "bidden by his lord" in notes, f"p={p} notes={notes}")
        # winter does not hold a bidden man back
        wv = visits.get(conn, vsum)
        wv["arrive_day"] = datetime.date(datetime.date.fromordinal(arrive).year + 1, 1, 15).toordinal()
        wv["road"] = 6
        p_w, _n = visits._willingness(conn, wv, cv)
        check("... and a winter road does not lower it", p_w >= 0.9, f"p={p_w}")
        # an ill man cannot ride
        row = _one(conn, "MATCH (c:Character {id: $c}) RETURN c.health", {"c": cv})
        health0 = row[0] if row else None
        conn.execute("MATCH (c:Character {id: $c}) SET c.health = 10", {"c": cv})
        r_ill = visits.npc_answer(conn, vsum)
        check("a commoner too ill to ride declines the summons (ill_health)",
              r_ill is not None and r_ill["answer"] == "no" and r_ill.get("why") == "ill_health",
              str(r_ill))
        if health0 is not None:
            conn.execute("MATCH (c:Character {id: $c}) SET c.health = $h", {"c": cv, "h": health0})
        visits.cancel(conn, vsum)

        # -- the train: alone or with his own household; the table
        check("tier of a commoner is 0, of a count at least 2",
              noble_travel._tier_of(cv) == 0 and noble_travel._tier_of(rulers[0]) >= 2)
        check("a commoner's table is cheaper than a count's, in coin and in food",
              visits.day_cost(0, 1, 0)["coin"] < visits.day_cost(2, 1, 0)["coin"]
              and visits.day_cost(0, 1, 0)["pd"] <= visits.day_cost(2, 1, 0)["pd"]
              and visits.day_cost(0, 1, 0)["coin"] < visits.day_cost(1, 1, 0)["coin"])
        ec = visits.expected_cost(conn, cv, lord1, 3)
        ec2 = visits.expected_cost(conn, rulers[0], lord1, 3)
        check("the composer's quote for a commoner is one head, no guards, a commoner's tier",
              ec["tier"] == 0 and ec["heads"] == 1 and ec["guards"] == 0
              and ec["per_day"]["coin"] < ec2["per_day"]["coin"], str(ec))

        fund(lord1, 5000)
        day = far_day()
        _set_day(conn, day)
        rd = visits._road(conn, cv, lord_fort)
        arrive = day + rd + 3
        vid = visits.create(conn, cv, lord1, "summons", arrive, 3, "host")
        visits.agree(conn, vid)
        before = chest(lord1)
        d = arrive - rd
        _set_day(conn, d)
        visits.daily_step(conn, d)
        v = visits.get(conn, vid)
        j = _journey(vid)
        if v["state"] == "riding" and j is not None:
            check("he rides as a real, public train of tier 0", j.get("tier") == 0 and j.get("public") is True,
                  f"tier={j.get('tier')}")
            party = j.get("party") or {}
            fam = set(noble_travel._household_party(cv, visits.home_place(conn, cv)))
            check("no guards and no knights ride with him",
                  not (party.get("guards") or []), str(party))
            check("whoever rides with him is of his own household",
                  set(party.get("companions") or []) <= fam, f"{party} fam={fam}")
            legs = max(1, len(j.get("itinerary") or []))
            d = d + legs + visits.ARRIVE_GRACE_DAYS
            _set_day(conn, d)
            visits.daily_step(conn, d)
            v = visits.get(conn, vid)
        else:
            r = _row(vid)
            check("(no road to build: he is at the hall at once) with no guards",
                  r is not None and not (r.get("guards") or []), str(r))
        check("he is staying", v["state"] == "staying", v["state"])
        tier, heads, gds = visits._party_of(conn, v)
        check("at the table he is tier 0 with no guards", tier == 0 and gds == 0, f"{tier} {heads} {gds}")
        f = visits.facts_of(conn, vid)
        spent = before - chest(lord1)
        check("his first day's table was charged to the lord's house, at a commoner's rate",
              spent == int(f.get("hosted_coin") or 0)
              and 0 < spent <= visits.day_cost(0, heads, 0)["coin"], f"spent={spent} f={f}")
        check("... less than a count's would have been",
              spent < visits.day_cost(2, heads, 3)["coin"])

        # -- household party: spouse and little children only
        legal_seen = 0
        for cid in pool[:600]:
            if not visits.is_commoner(conn, cid):
                continue
            home = visits.home_place(conn, cid)
            fam = noble_travel._household_party(cid, home)
            if not fam:
                continue
            ok_all = True
            for k in fam:
                spouse = _one(conn, "MATCH (:Character {id: $a})-[:MARRIED_TO]-(:Character {id: $b}) "
                                    "RETURN 1", {"a": cid, "b": k}) is not None
                age = visits._age(conn, k)
                if not (spouse or (age is not None and age < 14)):
                    ok_all = False
            check(f"household party of {cid[:8]} is spouse / children under 14 only", ok_all, str(fam))
            legal_seen += 1
            if legal_seen >= 3:
                break
        if not legal_seen:
            print("  (note: no commoner in the first 600 has a household to bring; legality unprobed)")

        # -- asking to visit a commoner of a village: no keep
        om = visits.options(conn, pid, cv2)["modes"]["ask"]
        check("ask to visit a village commoner: ok False, code 'no_keep'",
              om["ok"] is False and om["code"] == "no_keep", str(om))
        check("... with plain words for the composer", om["reason"] == visits.REASON_TEXT["no_keep"]
              and om["reason"], om["reason"])
        vid_nk, code_nk = visits.create_proposal(conn, pid, cv2, pid, "friendship", today0 + 60, 3)
        check("... and the proposal itself is refused 'no_keep'", vid_nk is None and code_nk == "no_keep",
              f"{vid_nk} {code_nk}")
        okv, whyv = visits.verdict(conn, rulers[0], cv2, today0 + 80, "friendship", 3)
        check("... and any traveller's verdict says 'no_keep'", (okv, whyv) == (False, "no_keep"))
        # a commoner who lives in a castle can be asked on
        keep_c = None
        for cid, in _rows(conn, "MATCH (c:Character)-[:LOCATED_IN]->(l:LocationNode) "
                                "WHERE coalesce(c.is_dead, false) = false AND l.type = 'Fortification' "
                                "AND coalesce(c.is_noble, false) = false RETURN c.id ORDER BY c.id"):
            if visits.is_commoner(conn, cid) and visits.lives_in_keep(conn, cid) \
                    and visits.home_place(conn, cid) != host_fort \
                    and not guests._is_captive(conn, cid):
                keep_c = cid
                break
        if keep_c:
            omk = visits.options(conn, pid, keep_c)["modes"]["ask"]
            check("a commoner who lives in a castle is not 'no_keep'", omk["code"] != "no_keep", str(omk))
        else:
            print("  (note: no castle-dwelling commoner in this world)")

        # ==================================================================
        # 2. KIN in another lord's castle
        # ==================================================================
        print("2. kin in another lord's castle")
        kin_k, lord2 = None, None
        tried = 0
        for cid, in _rows(conn, "MATCH (c:Character) WHERE coalesce(c.is_dead, false) = false "
                                "AND coalesce(c.is_noble, false) = true AND c.id <> $p "
                                "RETURN c.id ORDER BY c.id", {"p": pid}):
            tried += 1
            if tried > 700:
                break
            if cid in rulers or guests._is_captive(conn, cid) or guests._in_field(conn, cid):
                continue
            L = visits.castle_lord(conn, cid)
            if not L or L == pid or L == cid:
                continue
            hf = visits.host_fort_of(conn, cid)
            if not hf or hf == host_fort or visits.is_commoner(conn, cid):
                continue
            if guests._is_dead_or_missing(conn, L) or guests._at_war_with(conn, pid, L) \
                    or guests._in_field(conn, L):
                continue
            day = far_day()
            ok, _w = visits.verdict(conn, pid, cid, day + 30, "friendship", 3)
            if not ok:
                continue
            kin_k, lord2 = cid, L
            break
        check("fixture: a noble living in another lord's castle", kin_k is not None)
        if kin_k:
            hf_k = visits.host_fort_of(conn, kin_k)
            check("castle_lord finds the castle's ruler, not the kin",
                  lord2 and lord2 != kin_k and visits.castle_lord(conn, kin_k, hf_k) == lord2)
            check("a ruler hosting at his own seat has no 'castle lord' but himself",
                  visits.castle_lord(conn, rulers[0]) == "")
            day = far_day()
            _set_day(conn, day)
            arrive = day + 30
            vk = visits.create(conn, pid, kin_k, "friendship", arrive, 3, "guest")
            check("the visit names the castle's lord", visits.get(conn, vk).get("lord") == lord2)
            # a lord who hates the guest refuses his roof
            set_op(lord2, pid, -90)
            set_op(kin_k, pid, 40)
            r = visits.npc_answer(conn, vk)
            check("a lord who hates the guest shuts his gate (decline: lord_refused)",
                  r is not None and r["answer"] == "no" and r.get("why") == "lord_refused"
                  and r.get("lord") == lord2, str(r))
            visits.apply_npc_answer(conn, vk)
            vkd = visits.get(conn, vk)
            check("... the visit is declined", vkd["state"] == "declined", vkd["state"])
            lines = visits.answer_lines(conn, {"recipient_cid": pid, "visit_id": vk})
            lord_nm = visits._name(conn, lord2)
            check("the reply's data line says the lord of the castle would not have them",
                  any("lord of the castle" in ln and lord_nm in ln and "would not have" in ln
                      for ln in lines), str(lines))
            check("the reply is still the kin's to write (he is the one who answered)",
                  (vkd.get("last") or {}).get("by") == kin_k)
            # a lord who likes him does not
            refused = 0
            for i in range(8):
                set_op(lord2, pid, 60)
                vi = visits.create(conn, pid, kin_k, "friendship", arrive + i, 3, "guest")
                ri = visits.npc_answer(conn, vi)
                if ri and ri.get("why") == "lord_refused":
                    refused += 1
                visits.cancel(conn, vi)
            check("a lord who likes the guest (almost) never refuses him", refused <= 1, f"refused={refused}")
            # an NPC guest refused by the castle lord does not ride in anyway
            gN = next(r_ for r_ in rulers if r_ not in (lord2, kin_k)
                      and visits.verdict(conn, r_, kin_k, arrive + 3, "friendship", 3)[0])
            set_op(lord2, gN, -95)
            set_op(kin_k, gN, -30)
            vn = visits.create(conn, gN, kin_k, "friendship", arrive + 3, 3, "guest")
            visits.apply_npc_answer(conn, vn)
            vnd = visits.get(conn, vn)
            check("an NPC guest the castle's lord refused is declined and does NOT come anyway",
                  vnd["state"] == "declined" and not vnd.get("unbidden"), str(vnd.get("state")))
            # the table: the castle lord's house pays, not the kin's
            gB = next(r_ for r_ in rulers if r_ not in (lord2, kin_k, gN)
                      and visits.verdict(conn, r_, kin_k, arrive + 9, "friendship", 3)[0])
            set_op(lord2, gB, 30)
            set_op(kin_k, gB, 30)
            vc = visits.create(conn, gB, kin_k, "friendship", arrive + 9, 3, "guest")
            visits.agree(conn, vc)
            fund(lord2, 5000)
            fund(kin_k, 5000)
            c_lord0, c_kin0 = chest(lord2), chest(kin_k)
            vcd = visits.get(conn, vc)
            vcd["arrive_day"] = arrive + 9
            visits._write(conn, vcd, "staying")
            visits.facts_add(conn, vc, "arrived_day", arrive + 9)
            _set_day(conn, arrive + 9)
            n = visits.charge_due(conn, visits.get(conn, vc), arrive + 9)
            fc = visits.facts_of(conn, vc)
            check("the first day was charged", n >= 1 and int(fc.get("hosted_coin") or 0) > 0, str(fc))
            check("the CASTLE LORD's house paid the table",
                  c_lord0 - chest(lord2) == int(fc.get("hosted_coin") or 0), f"{c_lord0} -> {chest(lord2)} {fc}")
            check("... and the kin's own chest did not move", chest(kin_k) == c_kin0,
                  f"{c_kin0} -> {chest(kin_k)}")
            check("the composer's quote is read against the castle lord's purse",
                  visits.expected_cost(conn, gB, kin_k, 3)["purse"] == chest(lord2))
            check("payer_of names the lord", visits.payer_of(conn, visits.get(conn, vc)) == lord2)
            # a ruler-hosted visit still bills the host
            vr = visits.create(conn, gB, rulers[-1], "friendship", arrive + 15, 3, "guest")
            check("a ruler hosting at his seat is his own payer",
                  not visits.get(conn, vr).get("lord")
                  and visits.payer_of(conn, visits.get(conn, vr)) == rulers[-1])
            visits.cancel(conn, vr)

        # ==================================================================
        # 3. UNANNOUNCED visits
        # ==================================================================
        print("3. unannounced visits")
        check("the share is 0.2", noble_travel.UNANNOUNCED_SHARE == 0.2)
        hits = sum(1 for i in range(3000)
                   if noble_travel._unannounced_roll(f"probe_{i}", 800000 + i))
        check("the keyed die rides about a fifth of the picks", 480 <= hits <= 720, f"hits={hits}")
        check("... deterministic per (soul, day)",
              noble_travel._unannounced_roll("x", 5) == noble_travel._unannounced_roll("x", 5))

        day = far_day()
        _set_day(conn, day)
        rides = {}
        pairs = [(a, b) for a in rulers for b in rulers if a != b]
        vidU = None
        for a, b in pairs[:60]:
            vidU = visits.ride_unannounced(conn, a, b, "visit_liege", day)
            if vidU:
                rides["npc"] = (a, b)
                break
        check("an unannounced ride between two rulers makes a visit", vidU is not None)
        if vidU:
            gU, hU = rides["npc"]
            vU = visits.get(conn, vidU)
            check("it is a visit record, flagged unannounced, started the same day (riding/staying)",
                  vU["unannounced"] is True and vU["state"] in ("riding", "staying"), str(vU["state"]))
            check("a short stay of 1-3 days", 1 <= int(vU["stay_days"]) <= 3, str(vU["stay_days"]))
            check("a plain reason that makes sense (passing / news / kin)",
                  vU.get("why_came") in ("passing", "news", "kin") and vU["purpose"] in ("friendship", "counsel", "kin"),
                  f"{vU.get('why_came')} {vU['purpose']}")
            check("the guest proposed and the host's answer is 'yes' (no letter first)",
                  vU["proposer"] == "guest" and not vU.get("letter")
                  and not [i for i in diplomacy.load_state(conn)["instruments"].values()
                           if (i.get("payload") or {}).get("visit_id") == vidU])
            check("the ledger records it", visits.facts_of(conn, vidU).get("unannounced") is True)
            jU = _journey(vidU)
            check("a real public train is on the road",
                  vU["state"] == "staying" or (jU is not None and jU.get("public") is True))
            check("the ledger view the verdict reads carries the flag",
                  visits._ledger_view(conn, vU)["unannounced"] is True)
            check("a node CREATE left no string NULL (detail is small)",
                  len(_one(conn, "MATCH (e:EventNode {id: $i}) RETURN e.detail", {"i": vidU})[0]) < 1024)
        # kin dropping by
        vidK = None
        for a, b in pairs[60:140]:
            if vidU and (a in rides["npc"] or b in rides["npc"]):
                continue
            vidK = visits.ride_unannounced(conn, a, b, "visit_kin", day)
            if vidK:
                break
        if vidK:
            check("a kin pick dropping by is 'kin'", visits.get(conn, vidK)["why_came"] == "kin"
                  and visits.get(conn, vidK)["purpose"] == "kin")

        # the verdict forgives a thin table more
        used = {x for p_ in rides.values() for x in p_}
        a2, b2 = [r for r in rulers if r not in used][:2] if len([r for r in rulers if r not in used]) >= 2 \
            else (rulers[0], rulers[1])
        v_plain = visits.create(conn, a2, b2, "friendship", today0 + 500, 3, "guest")
        v_unann = visits.create(conn, a2, b2, "friendship", today0 + 600, 3, "guest",
                                unannounced=True, why_came="passing")
        for vv in (v_plain, v_unann):
            visits.facts_add(conn, vv, "shortfall_days", 2)
        verdict_plain, _g = visits.verdict_server(conn, visits.get(conn, v_plain))
        verdict_unann, _g2 = visits.verdict_server(conn, visits.get(conn, v_unann))
        order = ["insulted", "disappointed", "indifferent", "content", "delighted"]
        check("two short days at the table: an unannounced guest is judged kinder than an announced one",
              order.index(verdict_unann) > order.index(verdict_plain),
              f"{verdict_plain} vs {verdict_unann}")
        visits.cancel(conn, v_plain)
        visits.cancel(conn, v_unann)

        # toward the player's seat: hidden, then seen, then capped
        free = [r for r in rulers if r not in used]
        day = far_day()
        _set_day(conn, day)
        gP = None
        vidP = None
        for r_ in free:
            vidP = visits.ride_unannounced(conn, r_, pid, "visit_vassal", day)
            if vidP:
                gP = r_
                break
        check("an unannounced ride to the player's seat is possible", vidP is not None)
        if vidP:
            vP = visits.get(conn, vidP)
            check("... it is host=player, agreed-and-started, unannounced",
                  vP["host"] == pid and vP["unannounced"] is True)
            check("NOT shown to the lord before it arrives (calendar fog)",
                  not [m for m in visits.mine(conn, pid) if m["id"] == vidP])
            check("... and no letter was written for it",
                  not [r_ for r_ in _rows(conn, "MATCH (i:ItemNode) WHERE i.id STARTS WITH 'ltr_' "
                                                "AND i.blob CONTAINS $v RETURN i.id", {"v": vidP})])
            jP = _journey(vidP)
            d = day
            if jP is not None:
                legs = max(1, len(jP.get("itinerary") or []))
                d = day + legs + visits.ARRIVE_GRACE_DAYS
                _set_day(conn, d)
                visits.daily_step(conn, d)
            vP = visits.get(conn, vidP)
            check("it arrives (staying) - and then he knows of it", vP["state"] == "staying"
                  and any(m["id"] == vidP for m in visits.mine(conn, pid)), vP["state"])
            ca = [rec for rec in (guests.load_state(conn).get("court_arrivals") or {}).values()
                  if isinstance(rec, dict) and rec.get("visitor_cid") == gP]
            check("the court arrival record is marked unannounced (the herald cries it so)",
                  bool(ca) and all(rec.get("unannounced") is True for rec in ca), str(ca)[:200])
            row = _row(vidP)
            check("arrivals reads the flag off the lodging row", row is not None
                  and arrivals._unannounced_visit(conn, row) is True)
            check("the steward's word of him says no word came ahead (data)",
                  "no word sent ahead" in " ".join(
                      arrivals._steward_arrival_facts(conn, gP, "noble", "", unannounced=True))
                  and "no word sent ahead" not in " ".join(
                      arrivals._steward_arrival_facts(conn, gP, "noble", "")))
            # at most one in 30 days
            second = None
            for r_ in free:
                if r_ == gP:
                    continue
                second = visits.ride_unannounced(conn, r_, pid, "visit_vassal", d)
                break
            check("a second unannounced guest at his seat within 30 days is refused", second is None)
            later = None
            for r_ in free:
                if r_ == gP:
                    continue
                _set_day(conn, d + 45)
                later = visits.ride_unannounced(conn, r_, pid, "visit_vassal", d + 45)
                if later:
                    break
            check("... after the thirty days another may come", later is not None)

        # the herald's data flag
        real_cry = herald.cry_arrival
        calls = []

        def fake_cry(conn_, fort_id, subject, now_min, **kw):
            calls.append(kw)
            return {"crier_cid": "", "stand_in": False, "heard": []}
        herald.cry_arrival = fake_cry
        try:
            arrivals._cry_arrival_safe(conn, host_fort, rulers[0], 1000, kind="noble", unannounced=True)
            arrivals._cry_arrival_safe(conn, host_fort, rulers[0], 1000, kind="noble")
            arrivals._cry_arrival_safe(conn, host_fort, rulers[0], 1000, kind="noble", unbidden=True)
        finally:
            herald.cry_arrival = real_cry
        check("the arrival cry is handed an `unannounced` DATA flag",
              len(calls) == 3 and calls[0].get("unannounced") is True)
        check("... and none for an announced guest (the call is as before)", "unannounced" not in calls[1])
        check("... the unbidden flag still travels alone", calls[2].get("unbidden") is True
              and "unannounced" not in calls[2])
        saved = (herald._client, herald._arrival_facts, herald._make_arrival_job, herald._enqueue_job)
        herald._client = lambda: object()
        herald._arrival_facts = lambda *a, **k: ["Name: A Guest."]
        herald._make_arrival_job = lambda client, snap, *a, **k: {"snap": snap}
        herald._enqueue_job = lambda job: job
        try:
            job = herald._queue_arrival_line(conn, rulers[0], False, "herald", rulers[0], host_fort,
                                             rulers[1], "noble", 1000, set(), pid, unannounced=True)
            job2 = herald._queue_arrival_line(conn, rulers[0], False, "herald", rulers[0], host_fort,
                                              rulers[1], "noble", 1000, set(), pid)
        finally:
            herald._client, herald._arrival_facts, herald._make_arrival_job, herald._enqueue_job = saved
        check("the cry's fact lines say he came unannounced (a data line)",
              bool(job) and "Unannounced:" in job["snap"]["facts"], str(job)[:200])
        check("... and only for him", bool(job2) and "Unannounced:" not in job2["snap"]["facts"])
        src_arr = inspect.getsource(arrivals)
        check("the hall-entry cry (A2) carries the court record's flag", "unannounced=vunann" in src_arr)
        check("the day pass wires the share: noble_travel.daily_pass rolls it",
              "_unannounced_roll(cid, today_ord)" in inspect.getsource(noble_travel.daily_pass)
              and "UNANNOUNCED_SHARE" in inspect.getsource(noble_travel))
    finally:
        try:
            conn.close()
            db.close()
        except Exception:
            pass
    print(f"\nvisits2_probe: {PASSED} passed, {FAILED} failed")
    return 1 if FAILED else 0


if __name__ == "__main__":
    sys.exit(main())
