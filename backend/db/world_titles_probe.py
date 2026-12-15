"""Probe: WORLD TITLES — every ruler holds his seat; some titles start free.

plan logs/world_titles/plan_v3.md (T1, T2, I). generate_rulers.ensure_rulers,
on a world's FIRST crowning (the forge's birth doctor), seats every duke and
king in a county of his own (a king also in his seat duchy), and frees a
share of titles from their de jure liege with a grace truce.

BIRTH checks — only on a world crowned this way (GameState.titles_born_day,
stamped by the claim pass) and not yet played past that day; any other world
prints SKIP: for them (a world born before the change shows none of this until
it is rerolled):
  W1  every title has exactly one holder, and he lives
  W2  every living Duke/King holder holds a Count title de jure under his
      own realm, and lives (home_id, else LOCATED_IN) in that county's fort
  W3  every King holds exactly one Duke title (his seat duchy, de jure under
      his kingdom) and a Count title de jure under that duchy
  W4  a holder's every title carries his top title's succession law and
      state religion (A3: the seat never splits from the crown)
  W5  the player's titles are the anchors he was forged with, plus (King
      start) the seat duchy CONTAINING his county, with title_player re-wired
      under it de jure and de facto (A4)
  W6  every independent title: independent_since > 0, no DE_FACTO edge, a
      de jure liege, and a live grace truce with that liege's realm top
  W7  no seat county or seat duchy is independent; nothing in the player's
      de jure subtree is; no independent title is the world-gen liege's
  W8  the independent shares are exactly the rolled ones and inside their
      bands (counties 0.08-0.18, duchies 0.15-0.35, +-half a title)

ANY world:
  L1  generate_rulers._title_lineage walks DE FACTO and stops at a free
      title (ensure_noble_matches' buckets): freeing a duchy cuts its
      kingdom off its counties' lineage; freeing the county cuts both.

    backend\\.venv\\Scripts\\python.exe backend\\db\\run_probes.py --probe world_titles_probe
"""
import os
import shutil
import sys
import tempfile

_HERE = os.path.dirname(os.path.abspath(__file__))
_BACKEND = os.path.dirname(_HERE)
if _BACKEND not in sys.path:
    sys.path.insert(0, _BACKEND)

from db import probe_harness as ph

PASSED = 0
FAILED = 0


def check(label, ok, detail=""):
    global PASSED, FAILED
    if ok:
        PASSED += 1
        print(f"  PASS {label}")
    else:
        FAILED += 1
        print(f"  FAIL {label}" + (f" - {detail}" if detail else ""))


def _rows(conn, q, p=None):
    return ph.rows(conn, q, p)


def _load(conn):
    """The title world, read with the probe's own queries."""
    w = {"tier": {}, "law": {}, "cap": {}, "dejure": {}, "defacto": {},
         "faith": {}, "holders": {}, "kids": {}, "free": {}}
    for tid, tier, law, since in _rows(
            conn, "MATCH (t:TitleNode) RETURN t.id, t.tier, t.succession_law, "
                  "coalesce(t.independent_since, 0) ORDER BY t.id"):
        w["tier"][tid] = tier or ""
        w["law"][tid] = law or ""
        if int(since or 0) > 0:
            w["free"][tid] = int(since)
    for tid, lid in _rows(conn, "MATCH (t:TitleNode)-[:CAPITAL_LOCATION]->"
                                "(l:LocationNode) RETURN t.id, l.id ORDER BY t.id, l.id"):
        w["cap"].setdefault(tid, lid)
    for rel, key in (("DE_JURE_VASSAL_OF", "dejure"), ("DE_FACTO_VASSAL_OF", "defacto")):
        for a, b in _rows(conn, f"MATCH (a:TitleNode)-[:{rel}]->(b:TitleNode) "
                                "RETURN a.id, b.id ORDER BY a.id, b.id"):
            w[key].setdefault(a, []).append(b)
    for a, bs in w["dejure"].items():
        w["kids"].setdefault(bs[0], []).append(a)
    for tid, rid in _rows(conn, "MATCH (t:TitleNode)-[:STATE_RELIGION]->"
                                "(r:ReligionNode) RETURN t.id, r.id ORDER BY t.id, r.id"):
        w["faith"].setdefault(tid, []).append(rid)
    for cid, tid, dead in _rows(
            conn, "MATCH (h:Character)-[:HOLDS_TITLE]->(t:TitleNode) "
                  "RETURN h.id, t.id, coalesce(h.is_dead, false) ORDER BY t.id, h.id"):
        w["holders"].setdefault(tid, []).append((cid, bool(dead)))
    w["by_holder"] = {}
    for tid, hs in w["holders"].items():
        for cid, dead in hs:
            if not dead:
                w["by_holder"].setdefault(cid, set()).add(tid)
    prow = _rows(conn, "MATCH (p:Character) WHERE 'Player' IN p.roles "
                       "RETURN p.id ORDER BY p.id")
    w["pid"] = prow[0][0] if prow else None
    return w


_RANK = {"Count": 0, "Duke": 1, "King": 2, "Emperor": 3}


def _top(w, cid):
    held = w["by_holder"].get(cid, set())
    return max(held, key=lambda t: (_RANK.get(w["tier"][t], -1), t)) if held else None


def _fort_tree(conn, county_loc):
    """The fort(s) of a county and everything inside them (three hops)."""
    out = set()
    for (fid,) in _rows(conn, "MATCH (c:LocationNode {id: $c})-[:CONTAINS]->"
                              "(f:LocationNode) WHERE f.type = 'Fortification' "
                              "RETURN f.id ORDER BY f.id", {"c": county_loc}):
        out.add(fid)
        out |= {r[0] for r in _rows(conn, "MATCH (f:LocationNode {id: $f})"
                                          "-[:CONTAINS*1..3]->(x:LocationNode) "
                                          "RETURN DISTINCT x.id", {"f": fid})}
    return out


def _homes(conn, cid):
    out = set()
    row = _rows(conn, "MATCH (c:Character {id: $c}) RETURN coalesce(c.home_id, '')",
                {"c": cid})
    if row and row[0][0]:
        out.add(row[0][0])
    out |= {r[0] for r in _rows(conn, "MATCH (c:Character {id: $c})-[:LOCATED_IN]->"
                                      "(l:LocationNode) RETURN l.id", {"c": cid})}
    return out


def _subtree(w, roots):
    out, stack = set(), list(roots)
    while stack:
        t = stack.pop()
        if t in out:
            continue
        out.add(t)
        stack.extend(w["kids"].get(t, ()))
    return out


def birth_checks(conn, today):
    from db import generate_rulers as gr
    from db import lieges
    w = _load(conn)
    pid = w["pid"]
    tier = w["tier"]

    # ---- W1 ----
    unheld = sorted(t for t in tier if not w["holders"].get(t))
    check("W1a no title is unheld", not unheld, f"{len(unheld)}: {unheld[:5]}")
    twice = sorted(t for t, hs in w["holders"].items() if len(hs) > 1)
    check("W1b no title has two holders", not twice, f"{len(twice)}: {twice[:5]}")
    dead = sorted(t for t, hs in w["holders"].items() if all(d for _c, d in hs))
    check("W1c every holder lives", not dead, f"{len(dead)}: {dead[:5]}")

    # ---- W2 ----
    rulers = sorted(c for c in w["by_holder"]
                    if tier.get(_top(w, c)) in ("Duke", "King"))
    landless, homeless = [], []
    for cid in rulers:
        held = w["by_holder"][cid]
        realm = _subtree(w, [t for t in held if tier[t] in ("Duke", "King")])
        counties = sorted(t for t in held if tier[t] == "Count" and t in realm)
        if not counties:
            landless.append((cid, _top(w, cid)))
            continue
        tree = set()
        for t in counties:
            if w["cap"].get(t):
                tree |= _fort_tree(conn, w["cap"][t])
        if not (_homes(conn, cid) & tree):
            homeless.append((cid, _top(w, cid), sorted(_homes(conn, cid))[:2]))
    check(f"W2a every living Duke/King holder ({len(rulers)}) holds a county of "
          "his own realm", rulers and not landless, f"{len(landless)}: {landless[:4]}")
    check("W2b ... and lives in its fort", not homeless,
          f"{len(homeless)}: {homeless[:4]}")

    # ---- W3 ----
    bad = []
    kings = sorted(c for c in w["by_holder"] if tier.get(_top(w, c)) == "King")
    for cid in kings:
        held = w["by_holder"][cid]
        king = _top(w, cid)
        duchies = sorted(t for t in held if tier[t] == "Duke")
        if len(duchies) != 1 or king not in w["dejure"].get(duchies[0], []):
            bad.append((cid, king, duchies))
            continue
        if not any(tier[t] == "Count" and duchies[0] in w["dejure"].get(t, [])
                   for t in held):
            bad.append((cid, king, duchies, "no seat county under it"))
    check(f"W3 every King ({len(kings)}) holds exactly one seat duchy and its "
          "seat county", kings and not bad, str(bad[:3]))

    # ---- W4 ----
    split = []
    for cid, held in sorted(w["by_holder"].items()):
        if len(held) < 2:
            continue
        top = _top(w, cid)
        for t in sorted(held - {top}):
            if w["law"][t] != w["law"][top]:
                split.append((t, "law", w["law"][t], w["law"][top]))
            if w["faith"].get(top) and w["faith"].get(t) != w["faith"].get(top):
                split.append((t, "faith", w["faith"].get(t), w["faith"].get(top)))
    check("W4a every sub-title carries its top title's law and state religion",
          not split, f"{len(split)}: {split[:3]}")
    heirs = {}
    for kid, tid, line in _rows(conn, "MATCH (k:Character)-[h:HEIR_TO]->(t:TitleNode) "
                                      "RETURN k.id, t.id, h.line_of_succession"):
        heirs.setdefault(tid, set()).add((kid, int(line or 0)))
    apart = []
    for cid, held in sorted(w["by_holder"].items()):
        top = _top(w, cid)
        for t in sorted(held - {top}):
            if heirs.get(t, set()) != heirs.get(top, set()):
                apart.append((t, top, len(heirs.get(t, ())), len(heirs.get(top, ()))))
    check("W4b every sub-title has its top title's line of succession",
          not apart, f"{len(apart)}: {apart[:3]}")

    # ---- W5 ----
    if not pid:
        print("  SKIP: W5 - no player in this world")
    else:
        mine = w["by_holder"].get(pid, set())
        ptop = _top(w, pid)
        ptier = tier.get(ptop)
        if ptier == "Count":
            want = {"title_player"}
            up = "title_liege"
        elif ptier == "Duke":
            want = {"title_player", "title_player_realm"}
            up = "title_player_realm"
        else:
            seat = sorted(t for t in mine if tier[t] == "Duke")
            want = {"title_player", "title_player_realm"} | set(seat[:1])
            up = seat[0] if seat else "?"
        check(f"W5a the {ptier}-start player holds exactly his anchors"
              + (" + his seat duchy" if ptier == "King" else ""),
              mine == want, f"{sorted(mine)} != {sorted(want)}")
        check("W5b title_player answers de jure and de facto to "
              + ("his seat duchy" if ptier == "King" else up),
              w["dejure"].get("title_player") == [up]
              and w["defacto"].get("title_player") == [up],
              f"jure {w['dejure'].get('title_player')} facto "
              f"{w['defacto'].get('title_player')}")
        if ptier == "King" and up != "?":
            inside = _rows(conn, "MATCH (d:LocationNode {id: $d})-[:CONTAINS]->"
                                 "(c:LocationNode {id: $c}) RETURN c.id",
                           {"d": w["cap"].get(up, ""),
                            "c": w["cap"].get("title_player", "")})
            check("W5c the player-king's seat duchy CONTAINS his county, and "
                  "answers to his kingdom",
                  bool(inside) and w["dejure"].get(up) == ["title_player_realm"]
                  and w["defacto"].get(up) == ["title_player_realm"],
                  f"inside={bool(inside)} jure={w['dejure'].get(up)} "
                  f"facto={w['defacto'].get(up)}")

    # ---- W6 ----
    free = sorted(w["free"])
    wrong = []
    for t in free:
        if w["defacto"].get(t):
            wrong.append((t, "de facto edge", w["defacto"][t]))
            continue
        jl = (w["dejure"].get(t) or [None])[0]
        if not jl:
            wrong.append((t, "no de jure liege"))
            continue
        realm = lieges.realm_top_title(conn, jl)
        until = [int(r[0] or 0) for r in _rows(
            conn, "MATCH (a:TitleNode)-[tr:TRUCE_WITH]-(b:TitleNode) "
                  "WHERE a.id = $a AND b.id = $b RETURN tr.until_day",
            {"a": t, "b": realm})]
        lo, hi = gr.INDEPENDENCE_TRUCE_DAYS
        if not any(today + lo - 1 <= u <= today + hi + 1 for u in until):
            wrong.append((t, "no grace truce with", realm, until))
    check(f"W6 every independent title ({len(free)}) is stamped, unfettered and "
          "under a grace truce with its de jure realm", not wrong, str(wrong[:3]))

    # ---- W7 ----
    seats = set()
    for cid, held in w["by_holder"].items():
        tiers = {tier[t] for t in held}
        for t in held:
            if tier[t] == "Count" and tiers & {"Duke", "King", "Emperor"}:
                seats.add(t)
            if tier[t] == "Duke" and tiers & {"King", "Emperor"}:
                seats.add(t)
    psub = _subtree(w, w["by_holder"].get(pid, set())) if pid else set()
    liege_held = set()
    for cid, _d in w["holders"].get("title_liege", ()):
        liege_held |= w["by_holder"].get(cid, set())
    check("W7a no seat county or seat duchy is independent",
          not (set(free) & seats), str(sorted(set(free) & seats)[:4]))
    check("W7b nothing in the player's de jure subtree is independent",
          not (set(free) & psub), str(sorted(set(free) & psub)[:4]))
    check("W7c none of the world-gen liege's titles is independent",
          not (set(free) & liege_held), str(sorted(set(free) & liege_held)[:4]))

    # ---- W8 ----
    pool_c, pool_d = [], []
    for t in sorted(tier):
        if not w["dejure"].get(t) or t in psub or t in liege_held:
            continue
        hs = [c for c, d in w["holders"].get(t, ()) if not d]
        if not hs or hs[0] == pid:
            continue
        tiers = {tier[x] for x in w["by_holder"].get(hs[0], set())}
        if tier[t] == "Count" and not (tiers & {"Duke", "King", "Emperor"}):
            pool_c.append(t)
        elif tier[t] == "Duke" and not (tiers & {"King", "Emperor"}) \
                and t != "title_liege":
            pool_d.append(t)
    c_share, d_share = gr.independence_shares([t for t in tier if tier[t] == "King"])
    stray = sorted(set(free) - set(pool_c) - set(pool_d))
    check("W8a every independent title was eligible", not stray, str(stray[:4]))
    for name, pool, share, band in (
            ("counties", pool_c, c_share, gr.INDEPENDENT_COUNTY_SHARE),
            ("duchies", pool_d, d_share, gr.INDEPENDENT_DUCHY_SHARE)):
        got = len(set(free) & set(pool))
        want = int(round(share * len(pool)))
        lo, hi = band[0], band[0] + band[1]
        slack = 0.5 / len(pool) if pool else 1.0
        measured = got / len(pool) if pool else 0.0
        print(f"  [share] {name}: {got}/{len(pool)} = {measured:.3f} "
              f"(rolled {share:.3f}, band {lo:.2f}-{hi:.2f})")
        check(f"W8 {name}: {got} of {len(pool)} free, as rolled ({want})",
              got == want, f"rolled share {share:.3f}")
        check(f"W8 {name}: share {measured:.3f} inside its band "
              f"{lo:.2f}-{hi:.2f} (+-{slack:.3f})",
              lo - slack <= measured <= hi + slack)


def lineage_check(conn, today):
    """L1, on any world: mutates the copy (frees titles), so it runs last."""
    from db import generate_rulers as gr
    from db import titles
    w = _load(conn)
    tier = w["tier"]
    shape = None
    for c in sorted(tier):
        if tier[c] != "Count" or c in w["free"]:
            continue
        d = (w["defacto"].get(c) or [None])[0]
        if not d or tier.get(d) != "Duke" or d in w["free"]:
            continue
        k = (w["defacto"].get(d) or [None])[0]
        if not k or tier.get(k) != "King" or k in w["free"]:
            continue
        shape = (c, d, k)
        break
    if not shape:
        print("  SKIP: L1 - no county -> duchy -> kingdom de facto chain here")
        return
    c, d, k = shape
    check("L1a a county's lineage is its de facto duchy and kingdom",
          gr._title_lineage(conn, c) == (d, k), str(gr._title_lineage(conn, c)))
    titles.set_independent(conn, d, today)
    check("L1b its duchy freed: the kingdom drops out of the county's lineage",
          gr._title_lineage(conn, c) == (d, None), str(gr._title_lineage(conn, c)))
    check("L1c ... and out of the duchy's own",
          gr._title_lineage(conn, d) == (d, None), str(gr._title_lineage(conn, d)))
    titles.set_independent(conn, c, today)
    check("L1d the county freed: no duchy and no kingdom above it",
          gr._title_lineage(conn, c) == (None, None), str(gr._title_lineage(conn, c)))


def run_tests():
    src = ph.resolve_src_db(_BACKEND)
    base = os.environ.get("SOVEREIGN_PROBE_WORK_DIR") or None
    tmp = tempfile.mkdtemp(prefix="world_titles_probe_", dir=base)
    os.environ["SOVEREIGN_WORLD_DIR"] = ph._normalize_windows_path(tmp)
    os.environ.setdefault("SOVEREIGN_NO_LLM", "1")
    db = conn = None
    try:
        dst = ph.fresh_world(tmp, src, "world_titles")
        db, conn = ph.open_world(dst)
        ph.assert_single_identity()
        from db import generate_rulers as gr
        row = _rows(conn, "MATCH (g:GameState) RETURN g.current_date")
        today = row[0][0].toordinal() if row and row[0][0] else 0
        try:
            mrow = _rows(conn, f"MATCH (g:GameState) RETURN "
                               f"coalesce(g.{gr.BIRTH_MARKER_COLUMN}, 0)")
            marker = int(mrow[0][0] or 0) if mrow else 0
        except Exception:
            marker = 0
        print("[birth] seats and independence at the first crowning")
        if not marker:
            print("SKIP: W1-W8 - this world was crowned before world-titles "
                  f"(no GameState.{gr.BIRTH_MARKER_COLUMN}); reroll it to check them")
        elif today != marker:
            print(f"SKIP: W1-W8 - this world has been played {today - marker} "
                  "day(s) since its birth; they hold at birth only")
        else:
            birth_checks(conn, today)
        print("[any] the noble-match lineage walks de facto")
        lineage_check(conn, today)
    finally:
        ph.close_world(db, conn)
        shutil.rmtree(tmp, ignore_errors=True)

    print(f"\n{PASSED} passed, {FAILED} failed")
    if FAILED:
        print("FAILED TESTS ABOVE")
        sys.exit(1)


if __name__ == "__main__":
    run_tests()
