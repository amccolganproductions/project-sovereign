"""The king's subsidy (economy epic M5) - db/subsidy.py, driven from ruler_ai.after_commit.

Verifies, with a real king and his real realm in a world COPY:
1. NO CAUSE, NO SUBSIDY: a king with no war, no ransom, no threat, no ambition is refused (a thin purse alone is
   no cause); a Count is "not_a_king"; an old finance state with no "subsidy" key reads fine.
2. A WAR is a cause, asked ONCE: the second ask on the same war is "already_asked"; a different cause while the
   first is still collecting is "collecting".
3. COLLECTION by the hook: ruler_ai.after_commit on a "subsidy_collect" descriptor. Nothing in the month of the
   ask; then 3 months of 1/45 - the county folk's folk_d, every soul's Character.gold above a month of his
   station's income, a merchant above his stake; a clergyman and the church_d untouched; a 4th month takes nothing.
4. THE TWENTIETH: a vassal Count's chest keeps a twentieth of what his county paid; a county the king holds
   himself pays straight to the king's top title.
5. COSTS: unrest +SUBSIDY_UNREST in each paying county each month; a rich payer's opinion of the king falls.
6. COIN CONSERVED: every title chest + Character.gold + folk_d + church_d sums the same after each month, and
   the king's chest gain equals the record's taken_d.
7. TEMPER: decide_npc is deterministic; a cautious king never asks at the chest stage; a greedy one asks.
    backend\\.venv\\Scripts\\python.exe backend\\db\\run_probes.py --probe subsidy_probe
"""
import datetime
import os
import shutil
import sys
import tempfile

_HERE = os.path.dirname(os.path.abspath(__file__))
_BACKEND = os.path.dirname(_HERE)
if _BACKEND not in sys.path:
    sys.path.insert(0, _BACKEND)

if not os.environ.get("SOVEREIGN_WORLD_DIR") \
        and not os.environ.get("SOVEREIGN_PROBE_SRC_DB"):
    print("REFUSING to run: SOVEREIGN_WORLD_DIR unset - use run_probes.py "
          "(the live world must never be opened by a probe).")
    sys.exit(2)
os.environ.setdefault("SOVEREIGN_NO_LLM", "1")

from db import probe_harness as ph  # noqa: E402

PASSED, FAILED = [], []


def check(name, cond, detail=""):
    (PASSED if cond else FAILED).append(name)
    print(("PASS " if cond else "FAIL ") + name + (f" - {detail}" if detail and not cond else ""))


def main():
    work = tempfile.mkdtemp(prefix="subsidy_probe_", dir=os.environ.get("SOVEREIGN_PROBE_WORK_DIR") or None)
    db = conn = None
    try:
        src = ph.resolve_src_db()
        if not os.path.exists(src):
            check("source world exists", False, f"no world at {src}")
        else:
            db, conn = ph.open_world(ph.fresh_world(work, src, "subsidy_probe"))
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
    if FAILED:
        print("FAILED:")
        for f in FAILED:
            print(f"  {f}")
    return 1 if FAILED else 0


def rows(conn, q, p=None):
    return ph.rows(conn, q, p)


def total_coin(conn, econ_st):
    t = rows(conn, "MATCH (t:TitleNode) RETURN coalesce(sum(t.gold), 0)")[0][0]
    c = rows(conn, "MATCH (c:Character) RETURN coalesce(sum(c.gold), 0)")[0][0]
    cty = 0
    for rec in (econ_st.get("counties") or {}).values():
        if isinstance(rec, dict):
            cty += int(rec.get("folk_d") or 0) + int(rec.get("church_d") or 0)
    return int(t) + int(c) + cty


def gold(conn, cid):
    return int(rows(conn, "MATCH (c:Character {id: $i}) RETURN coalesce(c.gold, 0)", {"i": cid})[0][0])


def chest(conn, tid):
    return int(rows(conn, "MATCH (t:TitleNode {id: $i}) RETURN coalesce(t.gold, 0)", {"i": tid})[0][0])


def set_gold(conn, cid, v):
    conn.execute("MATCH (c:Character {id: $i}) SET c.gold = $g", {"i": cid, "g": int(v)})


def opinion(conn, a, b):
    r = rows(conn, "MATCH (a:Character {id: $a})-[r:OPINION_OF]->(b:Character {id: $b}) RETURN r.score",
             {"a": a, "b": b})
    return int(r[0][0] or 0) if r else 0


def souls_of_county(conn, loc):
    """Adult living souls whose home is inside county location `loc`: [(cid, roles, noble)]."""
    return rows(conn, "MATCH (co:LocationNode {id: $l})-[:CONTAINS*1..6]->(h:LocationNode) "
                      "MATCH (c:Character) WHERE c.home_id = h.id AND coalesce(c.is_dead, false) = false "
                      "AND NOT 'Player' IN c.roles AND c.dob IS NOT NULL "
                      "RETURN c.id, c.roles, coalesce(c.is_noble, false), c.dob ORDER BY c.id", {"l": loc})



def deed_rows(conn, kind):
    """[(deed id, facts, {cid: role})] of every deed of `kind`, by id."""
    out = []
    for did, facts in rows(conn, "MATCH (d:Deed) WHERE d.kind = $k RETURN d.id, d.facts ORDER BY d.id", {"k": kind}):
        roles = {c: r for c, r in rows(
            conn, "MATCH (c:Character)-[r:INVOLVED_IN]->(d:Deed {id: $d}) RETURN c.id, r.role", {"d": did})}
        out.append((did, facts or "", roles))
    return out


def word_events(conn, kind):
    """ids of the Word's event nodes for `kind` (word.send_word's template key)."""
    return [r[0] for r in rows(conn, "MATCH (e:EventNode) WHERE e.template_key = $t RETURN e.id ORDER BY e.id",
                               {"t": f"word_{kind}"})]


def run(conn):
    from db import econ, lieges, purse, ruler_ai, soul_spend, subsidy, merchant_purse
    from db.schedule_model import CLERGY_ROLES

    ph.wire(conn)
    pid = lieges.player_id(conn)
    w_ord, w_date = econ.world_date(conn)

    # ---- a king (or emperor) not the player's, with a realm of counties
    pick = None
    for tid, tier in rows(conn, "MATCH (t:TitleNode) WHERE t.tier IN ['King', 'Emperor'] RETURN t.id, t.tier "
                                "ORDER BY t.tier DESC, t.id"):
        h = lieges.holder_of(conn, tid)
        if not h or h == pid or lieges.top_title(conn, h) != tid:
            continue
        realm = subsidy.realm_counties(conn, tid)
        if len(realm) >= 3 and (not pick or len(realm) > len(pick[2])) and len(realm) <= 80:
            pick = (tid, h, realm)
            break
    check("0 the world offers a king with a realm of counties", pick is not None)
    if not pick:
        return
    top, king, realm = pick
    # two counties for the test: A held by a vassal Count (the twentieth), B made the king's own
    held_by_other = [c for c in sorted(realm) if realm[c]["holder"] and realm[c]["holder"] != king]
    check("0b the realm has a county held by a vassal", len(held_by_other) >= 2, str(len(held_by_other)))
    if len(held_by_other) < 2:
        return
    ct_a, ct_b = held_by_other[0], held_by_other[1]
    holder_b = realm[ct_b]["holder"]
    conn.execute("MATCH (h:Character {id: $h})-[r:HOLDS_TITLE]->(t:TitleNode {id: $t}) DELETE r",
                 {"h": holder_b, "t": ct_b})
    conn.execute("MATCH (h:Character {id: $h}), (t:TitleNode {id: $t}) CREATE (h)-[:HOLDS_TITLE]->(t)",
                 {"h": king, "t": ct_b})
    realm = subsidy.realm_counties(conn, top)
    loc_a, loc_b = realm[ct_a]["loc"], realm[ct_b]["loc"]
    count_a = realm[ct_a]["holder"]
    check("0c county B is now the king's own", realm[ct_b]["holder"] == king)

    # ---- 1 no cause, no subsidy
    state = {}                                   # an old finance state: no "subsidy" key at all
    v = subsidy.can_ask(conn, king, None, w_ord, state, wars=[], war_st={})
    check("1a no war, ransom, threat or ambition -> refused (a thin purse is no cause)",
          not v["ok"] and v["reason"] == "no_cause", str(v))
    check("1b the refusal wrote nothing to the record", not subsidy.active(state))
    v = subsidy.can_ask(conn, count_a, None, w_ord, state, wars=[], war_st={})
    check("1c a Count may not ask", not v["ok"] and v["reason"] == "not_a_king", str(v))
    check("1d active() reads an empty state", subsidy.active({}) == {})

    # ---- 2 a war is a cause, once
    war = {"id": "probe_war", "attacker_title": top, "defender_title": "title_nowhere", "detail": ""}
    open_ = subsidy.causes_for(conn, king, w_ord, state, wars=[war], war_st={})
    check("2a a war that names his title is a cause", [c["id"] for c in open_] == ["war:probe_war"], str(open_))
    other_war = {"id": "other_war", "attacker_title": "title_x", "defender_title": "title_y", "detail": ""}
    check("2b a war between others is none",
          not subsidy.causes_for(conn, king, w_ord, state, wars=[other_war], war_st={}))

    # ---- set the money before the ask (the ask moves none)
    econ_st = econ.load(conn)
    cn = econ_st.setdefault("counties", {})
    for loc in (loc_a, loc_b):
        cn.setdefault(loc, {})
        cn[loc]["folk_d"] = 9000
        cn[loc]["church_d"] = 3000
    souls_a = souls_of_county(conn, loc_a)
    souls_b = souls_of_county(conn, loc_b)
    check("2c both counties have souls to tax", len(souls_a) >= 3 and len(souls_b) >= 3,
          f"{len(souls_a)}/{len(souls_b)}")
    if len(souls_a) < 3 or len(souls_b) < 3:
        return
    d_now = datetime.date.fromordinal(w_ord)

    def _adult(dob):
        dd = dob.date() if hasattr(dob, "date") else dob
        return (d_now - dd).days // 365 >= 18
    clergy = None
    for cid, roles, noble, dob in souls_a + souls_b:
        if {str(r) for r in (roles or [])} & CLERGY_ROLES and _adult(dob):
            clergy = clergy or cid
    clergy = clergy or next(s[0] for s in souls_a if _adult(s[3]))
    pool = [s for s in souls_a + souls_b if s[0] != clergy and s[0] != king and _adult(s[3])]
    if not {str(r) for r in (rows(conn, "MATCH (c:Character {id: $i}) RETURN c.roles", {"i": clergy})[0][0] or [])} \
            & CLERGY_ROLES:
        conn.execute("MATCH (c:Character {id: $i}) SET c.roles = $r", {"i": clergy, "r": ["Priest"]})
    # a rich lay soul in each county, one merchant (roles set), one pauper, a priest with a hoard
    rich_a = next(s[0] for s in pool if s in souls_a)
    rich_b = next(s[0] for s in pool if s in souls_b)
    merch = next(s[0] for s in pool if s[0] not in (rich_a, rich_b) and s in souls_a)
    pauper = next(s[0] for s in pool if s[0] not in (rich_a, rich_b, merch))
    conn.execute("MATCH (c:Character {id: $i}) SET c.roles = $r", {"i": merch, "r": ["Merchant"]})
    for cid in (rich_a, rich_b):
        conn.execute("MATCH (c:Character {id: $i}) SET c.roles = $r, c.is_noble = false", {"i": cid, "r": ["Farmer"]})
    set_gold(conn, rich_a, 5000)
    set_gold(conn, rich_b, 5000)
    set_gold(conn, merch, merchant_purse.SPEND_STAKE_D + 4500)
    set_gold(conn, pauper, 20)
    set_gold(conn, clergy, 8000)
    set_gold(conn, king, 7000)
    conn.execute("MATCH (t:TitleNode {id: $t}) SET t.gold = 1000", {"t": ct_a})
    conn.execute("MATCH (t:TitleNode {id: $t}) SET t.gold = 1000", {"t": top})

    def keep_of(cid):
        r = rows(conn, "MATCH (c:Character {id: $i}) RETURN c.roles, coalesce(c.is_noble, false), "
                       "coalesce(c.council_of, '')", {"i": cid})[0]
        return soul_spend.INCOME_D[soul_spend.station_of([str(x) for x in (r[0] or [])], bool(r[1]), bool(r[2]))]
    keep_a, keep_b = keep_of(rich_a), keep_of(rich_b)

    d0 = datetime.date.fromordinal(w_ord)
    ask_ord = d0.replace(day=10).toordinal()
    before_all = total_coin(conn, econ_st)
    v = subsidy.ask(conn, king, "war:probe_war", ask_ord, state, wars=[war], war_st={})
    check("2d the king at war may ask", v["ok"] and v["kind"] == "war", str(v))
    check("2e asking moved no coin", total_coin(conn, econ_st) == before_all and chest(conn, top) == 1000)
    sd = [d for d in deed_rows(conn, "subsidy_levied") if d[2].get(king) == "actor"]
    check("2e2 the ask mints ONE subsidy_levied deed, the king its actor, the cause a noun phrase",
          len(sd) >= 1 and any("what:a fifteenth for a war" in d[1] for d in sd), str(sd))
    n_sd = len(sd)
    v2 = subsidy.ask(conn, king, "war:probe_war", ask_ord, state, wars=[war], war_st={})
    check("2f a second ask on the same war is refused", not v2["ok"] and v2["reason"] == "already_asked", str(v2))
    check("2f2 ... and mints no second deed", len(deed_rows(conn, "subsidy_levied")) == n_sd)
    w0 = len(word_events(conn, "subsidy_levied"))
    subsidy._tell_player_levy(conn, "war:probe_unit", {"kind": "war"}, king, 0)
    check("2f3a a levy that took nothing real from the player writes him nothing (a due is not a taking)",
          len(word_events(conn, "subsidy_levied")) == w0, f"{w0} -> {len(word_events(conn, 'subsidy_levied'))}")
    subsidy._tell_player_levy(conn, "war:probe_unit", {"kind": "war"}, king, 100)
    check("2f3 a player whose purse is taxed gets the collector's LETTER (word event), not a toast",
          len(word_events(conn, "subsidy_levied")) == w0 + 1, f"{w0} -> {len(word_events(conn, 'subsidy_levied'))}")
    state.setdefault("ruler_ai", {}).setdefault("rulers", {}).setdefault(top, {})["threat_until"] = ask_ord + 90
    v3 = subsidy.can_ask(conn, king, None, ask_ord, state, wars=[], war_st={})
    check("2g a fresh cause while one is collecting waits", not v3["ok"] and v3["reason"] == "collecting", str(v3))
    state["ruler_ai"]["rulers"][top].pop("threat_until")

    # ---- 3..6 the collection, through the real hook, month by month
    rec = state["subsidy"]["asked"]["war:probe_war"]
    unrest0 = {ct: int((state.get("unrest") or {}).get(ct, 0)) for ct in (ct_a, ct_b)}
    op0 = opinion(conn, rich_a, king)
    # the month dates: the ask month, then the three after it, then a fourth
    def first_of(n):
        y, m = divmod(d0.year * 12 + d0.month - 1 + n, 12)
        return datetime.date(y, m + 1, 15)
    desc = {"descriptors": [{"kind": "subsidy_collect"}]}

    pass_0 = first_of(0)
    ruler_ai.after_commit(conn, state, desc, pass_0, econ=econ_st)
    check("3a the month of the ask collects nothing", not rec["done"] and chest(conn, top) == 1000)

    w_before_collect = len(word_events(conn, "subsidy_levied"))
    pg0 = gold(conn, pid)
    pc_chest = {t: chest(conn, t) for (t,) in rows(conn, "MATCH (:Character {id: $p})-[:HOLDS_TITLE]->(t:TitleNode) "
                                                         "RETURN t.id", {"p": pid})}
    ra, rb, mg, pg, cg = gold(conn, rich_a), gold(conn, rich_b), gold(conn, merch), gold(conn, pauper), gold(conn, clergy)
    folk_a, folk_b, church_a = cn[loc_a]["folk_d"], cn[loc_b]["folk_d"], cn[loc_a]["church_d"]
    for n in (1, 2, 3):
        t_before = total_coin(conn, econ_st)
        top_before, a_before = chest(conn, top), chest(conn, ct_a)
        ra, rb, mg = gold(conn, rich_a), gold(conn, rich_b), gold(conn, merch)
        fa, fb = cn[loc_a]["folk_d"], cn[loc_b]["folk_d"]
        taken0, kept0, cnt0 = rec["taken_d"], rec["kept_d"], dict(rec["counties"])
        ruler_ai.after_commit(conn, state, desc, first_of(n), econ=econ_st)
        check(f"3b.{n} the month was struck", len(rec["done"]) == n, str(rec["done"]))
        if n == 1:
            # a letter goes only for coin that really left the player's purse or his county chests; the levy
            # of a king whose realm does not hold him writes him nothing
            lost_real = pg0 - gold(conn, pid)
            letters = len(word_events(conn, "subsidy_levied")) - w_before_collect
            check("3b1 the collection tells the player only of coin really taken from him",
                  letters == 0 or lost_real > 0 or any(chest(conn, t) < c0 for t, c0 in pc_chest.items()),
                  f"letters {letters}, purse {pg0} -> {gold(conn, pid)}")
        check(f"3c.{n} a rich farmer pays 1/45 of the purse above a month's income",
              ra - gold(conn, rich_a) == (ra - keep_a) // 45 and rb - gold(conn, rich_b) == (rb - keep_b) // 45,
              f"a {ra - gold(conn, rich_a)} vs {(ra - keep_a) // 45}; b {rb - gold(conn, rich_b)} vs {(rb - keep_b) // 45}")
        check(f"3d.{n} a merchant pays above his stake",
              mg - gold(conn, merch) == (mg - merchant_purse.SPEND_STAKE_D) // 45, f"{mg - gold(conn, merch)}")
        check(f"3e.{n} the folk pay 1/45 of folk_d",
              fa - cn[loc_a]["folk_d"] == fa // 45 and fb - cn[loc_b]["folk_d"] == fb // 45)
        check(f"3f.{n} the church and the clergy are exempt",
              cn[loc_a]["church_d"] == church_a and gold(conn, clergy) == cg)
        check(f"3g.{n} a soul under a month's income pays nothing", gold(conn, pauper) == pg)
        paid_a = rec["counties"][ct_a] - cnt0.get(ct_a, 0)
        paid_b = rec["counties"][ct_b] - cnt0.get(ct_b, 0)
        check(f"4a.{n} the Count keeps a twentieth of his county's coin",
              chest(conn, ct_a) - a_before == paid_a // 20 and paid_a > 0, f"{chest(conn, ct_a) - a_before} of {paid_a}")
        delta_c = {c: v - cnt0.get(c, 0) for c, v in rec["counties"].items()}
        # (every county the king holds himself, or that stands vacant, pays him whole: not only B)
        kings_own = {c for c, rc in realm.items() if not rc["holder"] or rc["holder"] == king}
        want_top = sum(v - (0 if c in kings_own else v // 20) for c, v in delta_c.items())
        check(f"4b.{n} the king's own county pays him all of it, the rest all but a twentieth",
              chest(conn, top) - top_before == want_top and paid_b > 0,
              f"{chest(conn, top) - top_before} vs {want_top}")
        check(f"6a.{n} coin is conserved", total_coin(conn, econ_st) == t_before)
        check(f"6b.{n} the record keeps the king's take",
              rec["taken_d"] - taken0 == chest(conn, top) - top_before)
        check(f"5a.{n} unrest rises in each taxed county",
              all(int(state["unrest"].get(ct, 0)) == unrest0[ct] + subsidy.SUBSIDY_UNREST * n for ct in (ct_a, ct_b)),
              str({ct: state["unrest"].get(ct) for ct in (ct_a, ct_b)}))
    check("5b a rich payer thinks less of the king", opinion(conn, rich_a, king) < op0,
          f"{op0} -> {opinion(conn, rich_a, king)}")
    check("3h three months close the levy", rec["closed"] and not subsidy.active(state))
    t_before = total_coin(conn, econ_st)
    ruler_ai.after_commit(conn, state, desc, first_of(4), econ=econ_st)
    check("3i a fourth month takes nothing", total_coin(conn, econ_st) == t_before and len(rec["done"]) == 3)
    again = len(rec["done"])
    rec["closed"] = False
    ruler_ai.after_commit(conn, state, desc, first_of(3), econ=econ_st)
    check("3j a replayed month is a no-op", len(rec["done"]) == again and total_coin(conn, econ_st) == t_before)
    rec["closed"] = True
    v4 = subsidy.ask(conn, king, "war:probe_war", first_of(5), state, wars=[war], war_st={})
    check("3k the same war cannot be asked again after it closes",
          not v4["ok"] and v4["reason"] == "already_asked", str(v4))

    # ---- 7 temper
    vals_hot = {"greed": 100, "rationality": 100, "boldness": 50}
    vals_shy = {"greed": 100, "rationality": 100, "boldness": -50}
    amb_state = {"ambitions": {top: {"stage": "chest", "target_top": "title_zz", "since": w_ord}}}
    fresh = {}
    got = [subsidy.decide_npc(conn, king, vals_hot, fresh, first_of(n), wars=[], war_st=amb_state) for n in range(12)]
    again2 = [subsidy.decide_npc(conn, king, vals_hot, fresh, first_of(n), wars=[], war_st=amb_state) for n in range(12)]
    check("7a a bold, greedy king asks at the chest stage, and decides the same way twice",
          got == again2 and any(got), str(got))
    shy = [subsidy.decide_npc(conn, king, vals_shy, {}, first_of(n), wars=[], war_st=amb_state) for n in range(12)]
    check("7b a cautious king never asks at the chest stage", not any(shy), str(shy))
    amb_state["ambitions"][top]["stage"] = "host"
    shy_host = [subsidy.decide_npc(conn, king, vals_shy, {}, first_of(n), wars=[], war_st=amb_state)
                for n in range(12)]
    check("7c ... but asks at the host stage", any(shy_host), str(shy_host))
    none = subsidy.decide_npc(conn, king, vals_hot, {}, first_of(0), wars=[], war_st={})
    check("7d with no cause the temper has nothing to decide", none is None)


if __name__ == "__main__":
    sys.exit(main())
