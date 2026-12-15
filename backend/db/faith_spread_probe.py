"""
faith_spread_probe.py - CONVERSION epic V4b (db/faith_spread.py): O3 the atheist seizure of church lands, C4 the
proselytisers, O2 conversion through marriage.

Verifies, on a world COPY with the cast minted on it (found by shape, so it passes on any world):
 O3. Only a county whose official faith is atheism and whose church holds coin is seizable; the church purse in full
     plus 20% of the folk's purse go to the ruler's TOP title chest and the total of coin in the world is exactly
     conserved; the ROBBED faith is the prior church head's faith, else the non-atheist plurality of the folk tally
     (never atheism itself), else the county's old faith; +30 unrest in the county; the robbed faith's fervor +15;
     every bordering ruler who keeps THAT faith (and no other) takes -50 of the seizer, once; a `church_seized` deed;
     the latch (twice is refused, and survives the county turning back and back again); the NPC rule (a Greedy or
     Ambitious atheist ruler, keyed, rare; never a Zealous or a plain one; one step a month); the player's act.
 C4. Who preaches: the Zealous and the clergy of PROSELYTIZING faiths only (never a closed faith, never atheism, never
     a child, never a secret believer); a commonly_secret faith only where it is the county's official faith. Off
     screen: a keyed monthly die and the V3 RULES answer convert one soul of the preacher's circle (the Zealous never,
     never the player). The keep: the intent exists, its offers name only askable souls and never the player, the
     walk ends in the V3 ask (a real conversion contract). The span: a no-op while span_tables has no entry; wired
     (menu target, weight, the beat's ask) once it has.
 O2. An arranged cross-faith wedding: the spouse who MOVES takes the other's faith by the rules answer; the Zealous
     never; a child never; the player is never converted by it; same-faith matches change nothing.

    backend\\.venv\\Scripts\\python.exe backend\\db\\run_probes.py --probe faith_spread_probe
"""
import datetime
import inspect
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

from db import probe_harness as ph  # noqa: E402

PASSED, FAILED = [], []
_N = [0]


def check(name, cond, detail=""):
    (PASSED if cond else FAILED).append(name)
    print(("PASS " if cond else "FAIL ") + name + (f" - {detail}" if detail and not cond else ""))


def rows(conn, q, p=None):
    return ph.rows(conn, q, p)


def one(conn, q, p=None):
    r = rows(conn, q, p)
    return r[0] if r else None


def main():
    work = tempfile.mkdtemp(prefix="faith_spread_probe_", dir=os.environ.get("SOVEREIGN_PROBE_WORK_DIR") or None)
    db = conn = None
    try:
        src = ph.resolve_src_db()
        if not os.path.exists(src):
            check("source world exists", False, f"no world at {src}")
        else:
            db, conn = ph.open_world(ph.fresh_world(work, src, "faith_spread_probe"))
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
    from db import clergy_gen, conversion, deeds, diplomacy as dp, econ, econ_step, faith_policy as fp
    from db import faith_spread as fs, idle_engine, lieges, marriage_player, matchmaking
    from db import religion, religion_catalog as cat, religion_engine
    from db import religion_mechanics as rm, span_choice, span_pursuits, span_tables
    from db.placeholder_generator import insert_placeholder_char

    ph.wire(conn)
    rm.ensure_schema(conn)
    dp.ensure_schema(conn)
    deeds.configure(conn)
    clergy_gen.ensure_church_clergy(conn)
    pid = lieges.player_id(conn)
    w_ord, _wd = econ.world_date(conn)
    h01 = religion.h01
    ATH = fs.ATHEISM
    check("0 setup: a player and a world date", bool(pid and w_ord))
    if not pid:
        return

    tmap = econ_step._county_titles_map(conn)                      # county -> Count title

    def roles_of(cid):
        r = one(conn, "MATCH (c:Character {id: $c}) RETURN c.roles", {"c": cid})
        return list((r[0] if r else None) or [])

    def faith_of(cid):
        return cat.resolve_id(religion.religion_of(conn, cid)[0] or "")

    def fervor(rid):
        return int(one(conn, "MATCH (r:ReligionNode {id: $r}) RETURN coalesce(r.fervor, 50)", {"r": rid})[0])

    def opinion(a, b):
        r = one(conn, "MATCH (a:Character {id: $a})-[e:OPINION_OF]->(b:Character {id: $b}) RETURN e.score",
                {"a": a, "b": b})
        return int(r[0]) if r else 0

    def set_traits(cid, traits):
        conn.execute("MATCH (c:Character {id: $c}) SET c.visible_traits = $t, c.hidden_traits = []",
                     {"c": cid, "t": list(traits)})

    def chest(tid):
        return int(one(conn, "MATCH (t:TitleNode {id: $t}) RETURN coalesce(t.gold, 0)", {"t": tid})[0])

    def purses(county):
        est = econ.load(conn)
        c = est["counties"][county]
        return int(c.get("church_d") or 0), int(c.get("folk_d") or 0)

    def set_purses(county, church, folk):
        est = econ.load(conn)
        est["counties"][county]["church_d"] = int(church)
        est["counties"][county]["folk_d"] = int(folk)
        econ.save(conn, est)

    def world_coin():
        a = one(conn, "MATCH (c:Character) RETURN sum(coalesce(c.gold, 0))")[0] or 0
        b = one(conn, "MATCH (t:TitleNode) RETURN sum(coalesce(t.gold, 0))")[0] or 0
        est = econ.load(conn)
        e = sum(int((c or {}).get("church_d") or 0) + int((c or {}).get("folk_d") or 0)
                for c in (est.get("counties") or {}).values() if isinstance(c, dict))
        return int(a) + int(b) + e

    def deeds_of(kind):
        return int(one(conn, "MATCH (d:Deed) WHERE d.kind = $k RETURN count(d)", {"k": kind})[0])

    # ---- the stage: counties held by distinct NPC rulers -------------------------------------------------------------
    npc_counties = []
    seen_h = set()
    for co in sorted(tmap):
        tid = tmap[co]
        h = fp.holder_of(conn, tid)
        if not h or "Player" in roles_of(h) or h in seen_h:
            continue
        if not isinstance((econ.load(conn)["counties"] or {}).get(co), dict):
            continue
        seen_h.add(h)
        npc_counties.append((co, tid, h))
    check("0 setup: at least six counties under distinct NPC rulers exist", len(npc_counties) >= 6,
          str(len(npc_counties)))
    if len(npc_counties) < 6:
        return
    # X1: the stage of the NPC rule; it should have a church head (the robbed faith by the head)
    pick = next((t for t in npc_counties if clergy_gen.church_head_of(conn, t[0])
                 and cat.church_forum(fp.official_faith(conn, t[1]))), npc_counties[0])
    npc_counties.remove(pick)
    X1, T1, H1 = pick
    (X2, T2, H2), (X3, T3, H3), (Y, TY, R), (Z, TZ, R2) = npc_counties[:4]
    A = fp.official_faith(conn, T1)
    B = next(r for r in sorted(cat.CATALOG) if r not in (A, ATH) and cat.church_forum(r)
             and not cat.CATALOG[r].get("secret_only")
             and one(conn, "MATCH (r:ReligionNode {id: $r}) RETURN r.id", {"r": r}))
    head1 = clergy_gen.church_head_of(conn, X1)
    head_faith = faith_of(head1) if head1 else ""

    # ================================================================== O3. the seizure
    set_purses(X1, 5000, 10000)
    set_purses(X2, 4000, 8000)
    set_purses(X3, 3000, 6000)
    check("O3a a county that is NOT atheist is not seizable and the act is refused",
          fs.seizable(conn, H1) == [] and not fs.seize(conn, H1)["ok"])
    religion.follow(conn, H1, ATH)
    check("O3b the ruler's public atheism lets his county's official faith be atheism",
          religion.set_state_faith(conn, T1, ATH) and fp.official_faith(conn, T1) == ATH)
    rowsx = fs.seizable(conn, H1)
    check("O3c the atheist county is seizable: church in full, 20% of the folk's purse as the redemption",
          len(rowsx) == 1 and rowsx[0]["tid"] == T1 and rowsx[0]["church"] == 5000
          and rowsx[0]["redeem"] == 10000 * fs.SEIZE_REDEEM_PCT // 100, str(rowsx))
    check("O3d a county with an EMPTY church is not seizable (nothing to take; no latch is burnt)",
          (set_purses(X1, 0, 10000) or fs.seizable(conn, H1) == []) and (set_purses(X1, 5000, 10000) or True))

    # the neighbourhood: X1 borders Y (ruler R, keeps the robbed faith) and Z (ruler R2, keeps another)
    W = head_faith or A                                     # the faith the seizure should rob
    B = next(r for r in sorted(cat.CATALOG) if r not in (W, ATH) and cat.church_forum(r)
             and not cat.CATALOG[r].get("secret_only")
             and one(conn, "MATCH (r:ReligionNode {id: $r}) RETURN r.id", {"r": r}))
    religion.follow(conn, R, W)
    religion.follow(conn, R2, B)
    orig_borders = econ_step._county_borders
    econ_step._county_borders = lambda c_: {X1: {Y, Z}, Y: {X1}, Z: {X1}}
    try:
        check("O3e the robbed faith is the prior CHURCH HEAD's faith (not county_faith: that is atheism now)",
              head1 is None or fs.robbed_faith(conn, X1, T1) == head_faith, f"{head_faith} {fs.robbed_faith(conn, X1, T1)}")
        # tally path: no head -> the non-atheist plurality; atheism is never the answer
        orig_head = clergy_gen.church_head_of
        clergy_gen.church_head_of = lambda c_, co_: None
        try:
            st = fp.load(conn)
            st.setdefault(fp.TALLY_KEY, {})[T1] = {"m": 1, "t": {ATH: 50, B: 3, A: 2}}
            fp.save_keys(conn, st)
            check("O3f no church head: the folk tally's NON-ATHEIST plurality is robbed (atheism, though largest, is not)",
                  fs.robbed_faith(conn, X1, T1) == B, fs.robbed_faith(conn, X1, T1))
            st = fp.load(conn)
            st[fp.TALLY_KEY][T1] = {"m": 1, "t": {ATH: 9}}
            st.setdefault(fp.KEY, {})[T1] = {**fp._new_record(), "old_faith": A}
            fp.save_keys(conn, st)
            check("O3g only atheists counted: the county's old faith (the policy record) is robbed",
                  fs.robbed_faith(conn, X1, T1) == A, fs.robbed_faith(conn, X1, T1))
            st = fp.load(conn)
            st[fp.KEY].pop(T1, None)
            st[fp.TALLY_KEY][T1] = {"m": 1, "t": {}}
            fp.save_keys(conn, st)
            check("O3h nothing known: no robbed faith ('')", fs.robbed_faith(conn, X1, T1) == "")
        finally:
            clergy_gen.church_head_of = orig_head
        st = fp.load(conn)
        st[fp.TALLY_KEY].pop(T1, None)
        fp.save_keys(conn, st)

        # ---- the NPC rule: keyed, rare, Greedy / Ambitious only
        base_m = w_ord // 30 + 1

        def month_with(ruler, pred, start=base_m):
            for k in range(start, start + 4000):
                if pred(h01(f"seize|{ruler}|{k}")):
                    return k
            return None

        m_hit = month_with(H1, lambda h: h < fs.SEIZE_P_MONTH)
        m_miss = month_with(H1, lambda h: h >= fs.SEIZE_P_GREEDY)
        check("O3i setup: a month the ruler's keyed die passes and one it fails were found", bool(m_hit and m_miss))
        fin = {"unrest": {T1: 10}}

        def month(k, fin_state=None):
            est_ = econ.load(conn)
            out = fs.month_step(conn, est_, fin_state if fin_state is not None else fin,
                                datetime.date.fromordinal(k * 30))
            econ.save(conn, est_)
            return out

        set_traits(H1, ["Diligent"])
        r1 = month(m_hit, {"unrest": {T1: 10}})
        check("O3j a ruler who is neither Greedy nor Ambitious never seizes, whatever the die", not r1["seized"])
        set_traits(H1, ["Zealous", "Greedy"])
        r2 = month(m_hit, {"unrest": {T1: 10}})
        check("O3k a Zealous ruler never seizes (even Greedy)", not r2["seized"])
        set_traits(H1, ["Greedy"])
        r3 = month(m_miss, {"unrest": {T1: 10}})
        check("O3l a Greedy ruler whose die fails does not (it is rare)", not r3["seized"])
        check("O3m nothing moved in all of that (coin, latch)", purses(X1) == (5000, 10000)
              and T1 not in fs._load_latch(conn))

        coin0, f_w, f_b = world_coin(), fervor(W), fervor(B)
        op_r, op_r2 = opinion(R, H1), opinion(R2, H1)
        top = lieges.top_title(conn, H1)
        chest0 = chest(top)
        un0 = fin["unrest"][T1]
        d0 = deeds_of("church_seized")
        r4 = month(m_hit)
        check("O3n a Greedy ruler whose keyed die passes seizes", r4["seized"] == [H1], str(r4))
        c_after, f_after = purses(X1)
        check("O3o the church is emptied and the redemption (20% of the folk's) left the folk's purse",
              c_after == 0 and f_after == 10000 - 2000, f"{c_after} {f_after}")
        check("O3p it all landed in the ruler's TOP title chest", chest(top) == chest0 + 5000 + 2000,
              f"{chest0} -> {chest(top)}")
        check("O3q coin is exactly conserved across the seizure", world_coin() == coin0, f"{coin0} {world_coin()}")
        check("O3r the county's unrest spiked by the seizure shock", fin["unrest"][T1] == un0 + fs.SEIZE_UNREST,
              str(fin))
        rob = (fs._load_latch(conn).get(T1) or {}).get("faith")
        check("O3s the latch records the robbed faith, and it is not atheism", rob == W and rob != ATH, str(rob))
        check("O3s2 the robbed faith's fervor rose by 15", fervor(W) == min(100, f_w + fs.SEIZE_FERVOR),
              f"{f_w} -> {fervor(W)}")
        check("O3t a bordering ruler of the robbed faith thinks 50 the less of the seizer",
              opinion(R, H1) == max(-100, op_r + fs.SEIZE_OPINION), f"{op_r} -> {opinion(R, H1)}")
        check("O3u a bordering ruler of ANOTHER faith is unmoved, and so is that faith's fervor",
              opinion(R2, H1) == op_r2 and fervor(B) == f_b, f"{op_r2} -> {opinion(R2, H1)}")
        check("O3v the deed is minted and the latch holds the county", deeds_of("church_seized") == d0 + 1
              and T1 in fs._load_latch(conn), f"{deeds_of('church_seized')} {fs._load_latch(conn).keys()}")
        # twice / again
        set_purses(X1, 3000, 10000)
        op1, fer1 = opinion(R, H1), fervor(W)
        again = fs.seize(conn, H1)
        check("O3w a second seizure of the same county is refused: no coin, no opinion, no fervor, no deed",
              not again["ok"] and purses(X1) == (3000, 10000) and opinion(R, H1) == op1 and fervor(W) == fer1
              and deeds_of("church_seized") == d0 + 1, str(again))
        r5 = month(month_with(H1, lambda h: h < fs.SEIZE_P_MONTH, m_hit + 1) or (m_hit + 1))
        check("O3x and the monthly rule does not seize it again", not r5["seized"])
        idem = month(m_hit)
        check("O3y the same month twice does nothing (idempotent on the month key)", not idem["seized"])
        # converting back: the county turns to another faith and back to atheism; the latch still holds
        religion.follow(conn, H1, A)
        religion.set_state_faith(conn, T1, A)
        religion.follow(conn, H1, ATH)
        religion.set_state_faith(conn, T1, ATH)
        check("O3z seize, convert back, turn atheist again: the latch still holds (no second harvest)",
              fs.seizable(conn, H1) == [] and not fs.seize(conn, H1)["ok"])
    finally:
        econ_step._county_borders = orig_borders

    # ---- the ledger of the seizure and non-atheist rulers
    check("O3aa a non-atheist realm's ruler (another county) has nothing to seize", fs.seizable(conn, H3) == [])

    # ---- the PLAYER: his act, the same reasons
    why0, _d0 = fs.seize_check(conn, pid)
    check("O3ab the player holding no county is told so (a reason, not an error)", why0 is not None, str(why0))
    conn.execute("MATCH (c:Character {id: $c})-[e:HOLDS_TITLE]->(t:TitleNode {id: $t}) DELETE e", {"c": H2, "t": T2})
    conn.execute("MATCH (c:Character {id: $c}), (t:TitleNode {id: $t}) CREATE (c)-[:HOLDS_TITLE]->(t)",
                 {"c": pid, "t": T2})
    why1, _d1 = fs.seize_check(conn, pid)
    check("O3ac a player whose county does not keep unbelief is told so", why1 is not None and "unbelief" in why1, str(why1))
    religion.follow(conn, pid, ATH)
    conn.execute("MATCH (c:Character {id: $c})-[r:SECRETLY_FOLLOWS]->(:ReligionNode) DELETE r", {"c": pid})
    check("O3ad the player may make his county atheist by his own public profession",
          religion.set_state_faith(conn, T2, ATH))
    why2, det2 = fs.seize_check(conn, pid)
    acts = marriage_player.self_acts(conn, pid)
    check("O3ae the faith card offers `seize_church` (ok, with the counties and the coin)",
          why2 is None and acts.get("seize_church", {}).get("ok") and det2["coin"] == 4000 + 1600, f"{why2} {det2}")
    coin1, top_p = world_coin(), lieges.top_title(conn, pid)
    chest_p = chest(top_p)
    got = fs.seize_church(conn, pid)
    check("O3af the player's seizure lands the sum in his top chest, conserved, with a fixed line",
          got["ok"] and chest(top_p) == chest_p + 5600 and world_coin() == coin1 and got["lines"], str(got))
    check("O3ag the player's seizure also has no robbed faith resolved from atheism itself",
          ATH not in got["faiths"], str(got["faiths"]))
    again_p = fs.seize_church(conn, pid)
    check("O3ah twice is refused with a reason", not again_p["ok"] and again_p["reason"], str(again_p))
    check("O3ai the act and its endpoint exist (player_api)",
          "player_faith_seize_church" in open(os.path.join(_BACKEND, "player_api.py"), encoding="utf-8").read())
    # restore the player's faith so later checks are not coloured by it
    religion.follow(conn, pid, "rel_catholic")

    # ================================================================== C4. who preaches
    P = next(r for r in sorted(cat.CATALOG) if fs.stance_of(r) == "proselytizing" and not cat.CATALOG[r].get("secret_only")
             and "commonly_secret" not in (cat.doctrine(r, "special", []) or [])
             and one(conn, "MATCH (r:ReligionNode {id: $r}) RETURN r.id", {"r": r}))
    CLOSED = next(r for r in sorted(cat.CATALOG) if fs.stance_of(r) == "closed" and not cat.CATALOG[r].get("secret_only")
                  and one(conn, "MATCH (r:ReligionNode {id: $r}) RETURN r.id", {"r": r}))
    SECRET = next((r for r in sorted(cat.CATALOG) if fs.stance_of(r) == "proselytizing"
                   and "commonly_secret" in (cat.doctrine(r, "special", []) or [])), None)
    check("C0 setup: a proselytizing faith, a closed one and a commonly-secret proselytizing one exist",
          bool(P and CLOSED and SECRET), f"{P} {CLOSED} {SECRET}")
    check("C1 faith_may_preach: proselytizing yes; closed no; atheism no; commonly_secret only on its own land",
          fs.faith_may_preach(P, "") and not fs.faith_may_preach(CLOSED, CLOSED) and not fs.faith_may_preach(ATH, ATH)
          and not fs.faith_may_preach(SECRET, P) and fs.faith_may_preach(SECRET, SECRET))
    check("C1b the Moon stays closed (user 11-02): no proselytising",
          not fs.faith_may_preach("rel_sisters_of_the_moon", "rel_sisters_of_the_moon")
          if "rel_sisters_of_the_moon" in cat.CATALOG else True)

    town = clergy_gen._county_town(conn, X3)[0]
    p_loc = (one(conn, "MATCH (c:Character {id: $c})-[:LOCATED_IN]->(l:LocationNode) RETURN l.id ORDER BY l.id",
                 {"c": pid}) or [town])[0]

    def place(cid, loc):
        conn.execute("MATCH (c:Character {id: $c})-[r:LOCATED_IN]->(:LocationNode) DELETE r", {"c": cid})
        conn.execute("MATCH (c:Character {id: $c}), (l:LocationNode {id: $l}) CREATE (c)-[:LOCATED_IN]->(l)",
                     {"c": cid, "l": loc})

    def mint(tag, faith, traits=(), roles=None, age=30, gender="Male", piety=50, loc=None):
        _N[0] += 1
        cid = f"ch_fsp{_N[0]:05x}"
        insert_placeholder_char(conn, cid, f"{tag}{_N[0]}", datetime.date(1066 - age, 3, 1), gender,
                                is_noble=False, roles=roles or ["Resident"], visible_traits=list(traits),
                                hidden_traits=[], piety=piety, religion_id=faith)
        if not one(conn, "MATCH (c:Character {id: $c})-[:FOLLOWS_RELIGION]->(r:ReligionNode) RETURN r.id", {"c": cid}):
            religion.follow(conn, cid, faith)
        place(cid, loc or town)
        return cid

    def setrel(a, b, table, score):
        if one(conn, f"MATCH (a:Character {{id: $a}})-[r:{table}]->(b:Character {{id: $b}}) RETURN r.score",
               {"a": a, "b": b}):
            conn.execute(f"MATCH (a:Character {{id: $a}})-[r:{table}]->(b:Character {{id: $b}}) SET r.score = $s",
                         {"a": a, "b": b, "s": int(score)})
        else:
            conn.execute(f"MATCH (a:Character {{id: $a}}), (b:Character {{id: $b}}) "
                         f"CREATE (a)-[:{table} {{score: $s}}]->(b)", {"a": a, "b": b, "s": int(score)})

    def fond(target, asker):
        for t in ("OPINION_OF", "ESTEEM_OF", "TRUST_OF"):
            setrel(target, asker, t, 90)

    here = religion.county_faith(conn, town)
    zeal = mint("Zeal", P, traits=["Zealous"])
    priest = mint("Priest", P, roles=["Priest"])
    plain = mint("Plain", P, traits=["Diligent"])
    check("C2 a Zealous soul of a proselytizing faith preaches", fs.preacher_faith(conn, zeal) == P if fs.faith_may_preach(P, here) else False)
    check("C3 so does the clergy of one (a priest)", fs.preacher_faith(conn, priest) == P)
    check("C4 an ordinary soul does not", fs.preacher_faith(conn, plain) == "")
    z_closed = mint("ZeC", CLOSED, traits=["Zealous"])
    check("C5 a Zealous soul of a CLOSED faith does not", fs.preacher_faith(conn, z_closed) == "")
    z_ath = mint("ZeA", ATH, traits=["Zealous"])
    check("C6 a Zealous atheist does not", fs.preacher_faith(conn, z_ath) == "")
    z_child = mint("ZeK", P, traits=["Zealous"], age=9)
    check("C7 a child does not", fs.preacher_faith(conn, z_child) == "")
    z_sec = mint("ZeS", P, traits=["Zealous"])
    conn.execute("MATCH (c:Character {id: $c}), (r:ReligionNode {id: $r}) CREATE (c)-[:SECRETLY_FOLLOWS]->(r)",
                 {"c": z_sec, "r": B if B != P else CLOSED})
    check("C8 a secret believer never preaches", fs.preacher_faith(conn, z_sec) == "")
    z_cath = mint("ZeCa", SECRET, traits=["Zealous"])
    check("C9 a commonly_secret faith's zealot does not preach where it is not the county's faith",
          cat.resolve_id(here) != SECRET and fs.preacher_faith(conn, z_cath) == "", here)
    t_town = fp.title_of_county(conn, X3)
    old_official = fp.official_faith(conn, t_town)
    religion.set_state_faith(conn, t_town, SECRET)
    religion._FAITH_CACHE.clear() if hasattr(religion, "_FAITH_CACHE") else None
    try:
        from db import pass_memo
        pass_memo.invalidate_all() if hasattr(pass_memo, "invalidate_all") else None
    except Exception:
        pass
    check("C10 ...but does where it is the county's official faith",
          religion.county_faith(conn, town) == SECRET and fs.preacher_faith(conn, z_cath) == SECRET,
          f"{fs.preacher_faith(conn, z_cath)} {religion.county_faith(conn, town)}")
    religion.set_state_faith(conn, t_town, old_official)

    # ---- off screen: the monthly die and the rules answer
    day_ord = w_ord + 5
    pre = mint("Pre", P, traits=["Zealous"])
    cyn = mint("CynT", CLOSED, traits=["Cynical"], piety=0)
    fond(cyn, pre)
    zt = mint("ZeT", CLOSED, traits=["Zealous"], piety=0)
    fond(zt, pre)
    kid = mint("Kid", CLOSED, traits=["Cynical"], age=8)
    orig_circle = fs.circle_of
    month_k = None
    for k in range(day_ord // 30, day_ord // 30 + 4000):
        if h01(f"preach|{pre}|{k}") < fs.PREACH_P_MONTH * fs.fervor_weight(conn, P):
            month_k = k
            break
    check("C11 setup: a month the preacher's keyed die passes was found", month_k is not None)
    fs.circle_of = lambda c_, cid_: [zt, kid, cyn] if cid_ == pre else orig_circle(c_, cid_)
    try:
        before_cyn, before_zt, before_kid = faith_of(cyn), faith_of(zt), faith_of(kid)
        # the circle is walked in a keyed order: the first askable soul is put the rules answer; one ask a month
        order = sorted([zt, kid, cyn], key=lambda x: (h01(f"preach|tgt|{pre}|{month_k}|{x}"), x))
        first_askable = next(t for t in order if t != kid)
        out = fs.preach_month(conn, month_k * 30, month_k)
        mine = dict(out).get(pre)
        if first_askable == cyn:
            check("C12 the V3 RULES answer converts the willing soul of the circle to the preacher's faith",
                  mine == cyn and faith_of(cyn) == P and faith_of(zt) == before_zt, str((out, mine)))
        else:
            check("C12 the Zealous soul asked first is refused by the rules: nobody converts that month",
                  not mine and faith_of(zt) == before_zt and faith_of(cyn) == before_cyn, str((out, mine)))
        check("C13 a child of the circle is never asked", faith_of(kid) == before_kid)
        check("C14 the conversion is a graph-level convert_soul: the `converted` deed exists",
              (not mine) or one(conn, "MATCH (c:Character {id: $c})-[:INVOLVED_IN]->(d:Deed) WHERE d.kind = 'converted' "
                                      "RETURN d.id", {"c": cyn}) is not None)
        # the other order: ask the willing one directly through the same helper
        got = fs.preach_off_screen(conn, pre, P, day_ord, 777777) if faith_of(cyn) != P else cyn
        check("C15 the willing soul can be converted by the same helper (rules, no model)",
              faith_of(cyn) == P and got in (cyn, ""), str((got, faith_of(cyn))))
        fs.circle_of = lambda c_, cid_: [zt]
        check("C16 the Zealous NEVER convert: asked every month, he stays",
              all(fs.preach_off_screen(conn, pre, P, day_ord, 880000 + i) == "" for i in range(5))
              and faith_of(zt) == CLOSED)
        keep9 = fs.player_keep(conn)
        old9 = one(conn, "MATCH (c:Character {id: $c})-[:LOCATED_IN]->(l:LocationNode) RETURN l.id ORDER BY l.id", {"c": pre})
        if keep9 and old9:
            fs.circle_of = lambda c_, cid_: [cyn] if cid_ == pre else orig_circle(c_, cid_)
            religion.follow(conn, cyn, CLOSED)
            conn.execute("MATCH (c:Character {id: $c})-[r:LOCATED_IN]->(:LocationNode) DELETE r", {"c": pre})
            conn.execute("MATCH (c:Character {id: $c}), (l:LocationNode {id: $l}) CREATE (c)-[:LOCATED_IN]->(l)",
                         {"c": pre, "l": sorted(keep9)[0]})
            out9 = dict(fs.preach_month(conn, month_k * 30, month_k))
            check("C16b a preacher standing in the PLAYER's keep does not turn souls off screen (the ask is on screen)",
                  pre not in out9 and faith_of(cyn) == CLOSED, str(out9))
            conn.execute("MATCH (c:Character {id: $c})-[r:LOCATED_IN]->(:LocationNode) DELETE r", {"c": pre})
            conn.execute("MATCH (c:Character {id: $c}), (l:LocationNode {id: $l}) CREATE (c)-[:LOCATED_IN]->(l)",
                         {"c": pre, "l": old9[0]})
        fs.circle_of = orig_circle
        circ = fs.circle_of(conn, pre)
        check("C17 the circle never holds the preacher or the player", pre not in circ and pid not in circ)
    finally:
        fs.circle_of = orig_circle
    z_dead = mint("Dead", P, traits=["Zealous"])
    conn.execute("MATCH (c:Character {id: $c}) SET c.is_dead = true", {"c": z_dead})
    check("C18 the dead do not preach", fs.preacher_faith(conn, z_dead) == "")

    # ---- the monthly step is idempotent on its month key, off for the closed
    est_ = econ.load(conn)
    fin_ = {}
    o1 = fs.month_step(conn, est_, fin_, datetime.date.fromordinal(w_ord))
    o2 = fs.month_step(conn, est_, fin_, datetime.date.fromordinal(w_ord))
    check("C19 the monthly step runs once per month (the second call is empty)",
          o2 == {"seized": [], "preached": []} and fin_.get(fs._FK, {}).get("m") == w_ord // 30, str((o1, o2)))

    # ---- the keep: the intent and its offers
    check("C20 `proselytise` is an idle intent, held fast like a hunt", "proselytise" in idle_engine.INTENTS)
    pre2 = mint("Pre2", P, traits=["Zealous"])
    cand = mint("Cand", CLOSED)
    ctx = {"co_present": [{"cid": cand, "name": "Candidus"}, {"cid": pid, "name": "the lord", "is_player": True},
                          {"cid": "ch_stranger", "name": "x", "stranger": True}],
           "people": [], "player_id": pid}
    day_k = None
    for k in range(w_ord, w_ord + 4000):
        if h01(f"preachoffer|{pre2}|{k}") < min(1.0, fs.PREACH_IDLE_P * fs.fervor_weight(conn, P)):
            day_k = k
            break
    check("C21 setup: a day the preacher is called to preach was found", day_k is not None)
    offers = fs.preach_offers(conn, pre2, ctx, day_k * 1440 + 600)
    check("C22 the offers name the askable soul, never the player nor a stranger",
          [o["listener_cid"] for o in offers] == [cand] and offers[0]["faith"] == P, str(offers))
    check("C23 an ordinary soul is offered nothing", fs.preach_offers(conn, plain, ctx, day_k * 1440 + 600) == [])
    other_day = next(k for k in range(w_ord, w_ord + 4000)
                     if h01(f"preachoffer|{pre2}|{k}") >= min(1.0, fs.PREACH_IDLE_P * fs.fervor_weight(conn, P)))
    check("C24 on a day the die does not call him, nothing is offered", fs.preach_offers(conn, pre2, ctx, other_day * 1440) == [])
    tgt = idle_engine._resolve_target({**ctx, "preach_offers": offers}, "Candidus")[0]
    check("C25 the offered listener can be NAMED as the intent's target", bool(tgt) and tgt.get("cid") == cand, str(tgt))
    src_found = inspect.getsource(idle_engine._finish_found)
    src_exec = inspect.getsource(idle_engine._execute)
    src_dec = inspect.getsource(idle_engine._decide_llm)
    check("C26 the walk ends in the V3 ask (_finish_found), _execute re-checks the offers, _decide_llm demotes the unoffered",
          "faith_spread.make_ask" in src_found and '"proselytise"' in src_exec and '"proselytise"' in src_dec)
    asked = fs.make_ask(conn, pre2, cand, w_ord)
    contracts_ = conversion.pair_contracts(conn, pre2, cand)
    check("C27 make_ask makes a REAL V3 conversion contract, answered by the rules here (no model): accepted or refused",
          asked.get("contract_id") and len(contracts_) >= 1 and asked.get("status") in ("accepted", "refused", "sealed"),
          str(asked))
    check("C27b a soul just asked is not asked again for REFUSAL_HOLD_DAYS (the V3 hold stands for the preacher too)",
          asked.get("ok") or not fs.preach_ok(conn, pre2, cand, w_ord))
    check("C28 the offer text is written (Opus) and names the listener and the faith",
          "{listener_name}" in fs.PROSELYTISE_CHOICE_TEXT and "{faith_name}" in fs.PROSELYTISE_CHOICE_TEXT)

    # ---- the span: a no-op until span_tables has the entry
    saved_pur = span_tables.PURSUITS.pop("proselytise", None)
    saved_npc = span_tables.NPC_PURSUITS
    saved_txt = span_choice.MENU_TEXTS.get("proselytise")
    try:
        check("C29 span_ready() is False while span_tables has no entry", not fs.span_ready())
        check("C30 and the menu targets are empty (a no-op)", fs.span_targets(conn, pre2, [cand]) == ([], 0.0))
        span_tables.PURSUITS["proselytise"] = dict(who="npc", skill="learning", vs=None, base=0.5, risky=False,
                                                    attraction=False, success=dict(preach=True), failure=dict())
        span_tables.NPC_PURSUITS = tuple(saved_npc) + ("proselytise",)
        span_choice.MENU_TEXTS["proselytise"] = ""
        check("C31 the entry alone is not enough while the menu text is blank",
              not fs.span_ready())
        span_choice.MENU_TEXTS["proselytise"] = "probe text"
        check("C32 entry + membership + text: span_ready", fs.span_ready())
        cand2 = mint("Cand2", CLOSED)
        ids, w = fs.span_targets(conn, pre2, [cand2, pid, pre2])
        check("C33 the targets are the askable known souls (not the player, not himself), weighted by fervor",
              ids == [cand2] and abs(w - fs.fervor_weight(conn, P)) < 1e-9, str((ids, w)))
        check("C34 a non-preacher gets no span target", fs.span_targets(conn, plain, [cand]) == ([], 0.0))
        menu = [{"id": "rest", "text": "r", "people": []},
                {"id": "proselytise", "text": "p", "people": [(cand, "C")], "weight": 2.0}]
        def n_picks(who):
            return sum(span_choice.fallback_pick(conn, who, {"id": f"s{k}"}, menu)["pursuit"] == "proselytise"
                       for k in range(300))
        nz, nn = n_picks(pre2), n_picks(plain)
        check("C35 the fallback table picks it, far more for a Zealous soul than for a plain one",
              nz > 0 and nz > nn, f"{nz} vs {nn}")
        eff = span_pursuits._apply_effects_table(
            conn, {}, pre2, ["Resident"], "proselytise", cand2, pid, "", {"preach": True},
            span_tables.PURSUITS["proselytise"], "success", 3, w_ord, w_ord, w_ord * 1440, "k", [])
        check("C37 the beat's success makes the V3 ask: a real contract now stands from preacher to target",
              "preach_status" in eff and len(conversion.pair_contracts(conn, pre2, cand2)) >= 1, str(eff))
        eff2 = span_pursuits._apply_effects_table(
            conn, {}, pre2, ["Resident"], "proselytise", pid, pid, "", {"preach": True},
            span_tables.PURSUITS["proselytise"], "success", 3, w_ord, w_ord, w_ord * 1440, "k", [])
        check("C38 ...and never at the lord", "preach_asked" not in eff2)
    finally:
        span_tables.PURSUITS.pop("proselytise", None)
        if saved_pur is not None:
            span_tables.PURSUITS["proselytise"] = saved_pur
        span_tables.NPC_PURSUITS = saved_npc
        span_choice.MENU_TEXTS["proselytise"] = saved_txt if saved_txt is not None else ""

    # ================================================================== O2. conversion through marriage
    today = datetime.date.fromordinal(w_ord)
    lord = mint("Lord", P, traits=["Diligent"])               # the anchor (a faith-P house)
    wife = mint("Wife", CLOSED, traits=["Cynical"], piety=0, gender="Female")
    fond(wife, lord)
    conn.execute("MATCH (a:Character {id: $a}), (b:Character {id: $b}) CREATE (a)-[:MARRIED_TO {matrilineal: false, "
                 "dowry: 0, dowry_from: '', dowry_to: '', wed: $w}]->(b)", {"a": wife, "b": lord, "w": today})
    conn.execute("MATCH (a:Character {id: $a}), (b:Character {id: $b}) CREATE (a)-[:MARRIED_TO {matrilineal: false, "
                 "dowry: 0, dowry_from: '', dowry_to: '', wed: $w}]->(b)", {"a": lord, "b": wife, "w": today})
    got = fs.on_wedding(conn, lord, wife, wife, lord, today)
    check("O2a the mover of a cross-faith match, willing by the rules, takes the anchor's faith",
          got and got.get("ok") and faith_of(wife) == P, str(got))
    check("O2b ...as a `converted` deed the word carries",
          one(conn, "MATCH (c:Character {id: $c})-[:INVOLVED_IN]->(d:Deed) WHERE d.kind = 'converted' RETURN d.id",
              {"c": wife}) is not None)
    check("O2c a match of ONE faith changes nothing", fs.on_wedding(conn, lord, wife, wife, lord, today) is None)
    zwife = mint("ZWife", CLOSED, traits=["Zealous"], piety=0, gender="Female")
    fond(zwife, lord)
    check("O2d a Zealous mover NEVER converts, however fond", fs.on_wedding(conn, lord, zwife, zwife, lord, today) is None
          and faith_of(zwife) == CLOSED)
    kidw = mint("KidW", CLOSED, traits=["Cynical"], age=12, gender="Female")
    check("O2e a child is never converted by a wedding", fs.on_wedding(conn, lord, kidw, kidw, lord, today) is None
          and faith_of(kidw) == CLOSED)
    before_p = faith_of(pid)
    check("O2f the PLAYER is never converted by a wedding: refused outright, his faith unmoved",
          fs.on_wedding(conn, lord, pid, pid, lord, today) is None and faith_of(pid) == before_p)
    devout = mint("Dev", CLOSED, traits=["Diligent"], piety=95, gender="Female")
    res_dev = fs.on_wedding(conn, lord, devout, devout, lord, today)
    check("O2g the devout and unmoved are not converted (a keyed rule, not a certainty)",
          res_dev is None and faith_of(devout) == CLOSED, str(res_dev))
    # the player is the ANCHOR: the NPC mover may take his faith (it is not HIS conversion)
    pf = faith_of(pid)
    wife2 = mint("Wife2", CLOSED if CLOSED != pf else B, traits=["Cynical"], piety=0, gender="Female")
    fond(wife2, pid)
    conn.execute("MATCH (a:Character {id: $a}), (b:Character {id: $b}) CREATE (a)-[:MARRIED_TO {matrilineal: false, "
                 "dowry: 0, dowry_from: '', dowry_to: '', wed: $w}]->(b)", {"a": wife2, "b": pid, "w": today})
    conn.execute("MATCH (a:Character {id: $a}), (b:Character {id: $b}) CREATE (a)-[:MARRIED_TO {matrilineal: false, "
                 "dowry: 0, dowry_from: '', dowry_to: '', wed: $w}]->(b)", {"a": pid, "b": wife2, "w": today})
    r_p = fs.on_wedding(conn, pid, wife2, wife2, pid, today)
    check("O2h a bride coming into the PLAYER's house may take his faith; he is not asked to change",
          (r_p is None or (r_p.get("ok") and faith_of(wife2) == pf)) and faith_of(pid) == pf, str(r_p))
    check("O2i matchmaking's arranged-wedding branch calls the door",
          "faith_spread.on_wedding" in inspect.getsource(matchmaking._wedding_scan))

    # the real thing: an arranged wedding through the scan. A son of a ruling house, a bride of another faith.
    ruler3 = H3
    son = mint("Son", P, traits=["Diligent"])
    conn.execute("MATCH (a:Character {id: $a}), (b:Character {id: $b}) CREATE (a)-[:IS_PARENT_OF]->(b)",
                 {"a": ruler3, "b": son})
    religion.follow(conn, ruler3, P)
    bride = mint("Bride", CLOSED, traits=["Cynical"], piety=0, gender="Female")
    fond(bride, son)
    wed_day = today + datetime.timedelta(days=2)
    ok_b = rm.betroth(conn, son, bride, wed_day)
    check("O2j setup: the cross-faith promise is written", bool(ok_b))
    if ok_b:
        conn.execute("MATCH (g:GameState) SET g.current_date = $d", {"d": wed_day})
        matchmaking._wedding_scan(conn, wed_day.toordinal(), [], {})
        wed = one(conn, "MATCH (a:Character {id: $a})-[:MARRIED_TO]->(b:Character {id: $b}) RETURN a.id",
                  {"a": son, "b": bride})
        check("O2k the arranged cross-faith wedding happened", wed is not None)
        check("O2l ...and the spouse who MOVED (the bride) took the house's faith by the rules answer",
              wed is None or faith_of(bride) == P, f"{faith_of(bride)}")
        check("O2m ...while the anchor (the ruler's son) kept his", faith_of(son) == P)

    # ================================================================== catalogue & coin
    from db import deed_catalog, virtues
    check("Z1 `church_seized` is in the catalogue, the reactions and the virtue map",
          "church_seized" in deed_catalog.CATALOG and "church_seized" in deed_catalog.REACTIONS
          and "church_seized" in virtues.DEED_VIRTUES)
    check("Z2 it betrays Zealous and Just (the honest poles of sacrilege and taking by decree)",
          set(virtues.DEED_VIRTUES["church_seized"][1]) == {"Zealous", "Just"}
          and not virtues.DEED_VIRTUES["church_seized"][0])


if __name__ == "__main__":
    sys.exit(main())
