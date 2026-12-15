"""
faith_restore_probe.py - MARRIAGE UNDER STRAIN, P6 (Sisters of the Moon live again; atheism may go public).

Verifies, on a world COPY with a cast minted on it:
 0. CATALOG. rel_matriarchal is live (not legacy), offered by wizard_religions / wizard_payload, choosable,
    divorce doctrine 'easy'; rel_atheism is secret_only but no longer legacy; choosable_ids still holds
    everything it held (old params.json keep loading); world_religions still seeds both nodes.
 1. THE MAP. religion_geography.paint on a synthetic map: the Moon holds a FEW counties (pockets, never a
    homeland, never the realm's own counties), deterministic per seed; the 'chaos' pool can draw it.
 2. MINORITY SOULS. roll_faith under a pagan state can yield the Moon; under a Christian one it never does.
    heretic_secret_faith can deal atheism (outside Christendom).
 3. WAR. A holy war is valid against the Moon and against atheism (anathema), the Moon may raise one, atheism
    (secret_only) never does.
 4. THE WIZARD. world_params accepts a player SECRET faith (atheism), refuses another or the same as public;
    worlds_api options list it apart; Cynical souls are still dealt atheism secretly (population_engine).
 5. DECLARING. declare_faith flips SECRETLY_FOLLOWS -> the public edge, mints the faith_declared deed (known
    to the declarer), and re-prices the souls who KNOW him by the exact faith-term delta (a devout Catholic
    with an opinion edge, one who only HAS_MET him); a stranger does not move; a second call refuses; the
    re-pricing is idempotent (an exposure first, then the declaration, charges once).
 6. THE CLERGY'S RITE STANDS. petition('convert') into atheism is still refused; the rite of reception
    re-prices the knowers by the new faith's term.
 7. THE REALM. A ruler who publicly follows atheism can make it a realm's state faith; a Catholic ruler cannot.

    backend\\.venv\\Scripts\\python.exe backend\\db\\run_probes.py --probe faith_restore_probe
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

if not os.environ.get("SOVEREIGN_WORLD_DIR") and not os.environ.get("SOVEREIGN_PROBE_SRC_DB"):
    print("REFUSING to run: SOVEREIGN_WORLD_DIR unset - use run_probes.py "
          "(the live world must never be opened by a probe).")
    sys.exit(2)
os.environ.setdefault("SOVEREIGN_NO_LLM", "1")

from db import probe_harness as ph  # noqa: E402

PASSED, FAILED = [], []
MOON, ATH, CATH = "rel_matriarchal", "rel_atheism", "rel_catholic"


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
    work = tempfile.mkdtemp(prefix="faith_restore_probe_", dir=os.environ.get("SOVEREIGN_PROBE_WORK_DIR") or None)
    db = conn = None
    try:
        pure()
        src = ph.resolve_src_db()
        if not os.path.exists(src):
            check("source world exists", False, f"no world at {src}")
        else:
            db, conn = ph.open_world(ph.fresh_world(work, src, "faith_restore_probe"))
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


def _synthetic_map(n_duchies=6, per=6):
    """A grid of counties, `per` to a duchy, BORDERS between grid neighbours."""
    titles, edges, nodes = [], [], []
    cid_at = {}
    k = 0
    for d in range(n_duchies):
        did = f"duchy_{d}"
        nodes.append({"id": did, "x": d * 10.0, "y": -5.0})
        titles.append({"id": f"t_{did}", "tier": "Duke", "capital_id": did})
        for j in range(per):
            cid = f"county_{k}"
            cid_at[(d, j)] = cid
            nodes.append({"id": cid, "x": d * 10.0 + (j % 3) * 3.0, "y": (j // 3) * 3.0})
            titles.append({"id": f"t_{cid}", "tier": "Count", "capital_id": cid})
            edges.append({"type": "CONTAINS", "from": did, "to": cid})
            k += 1
    for d in range(n_duchies):
        for j in range(per):
            a = cid_at[(d, j)]
            if j % 3 < 2:
                b = cid_at[(d, j + 1)]
                edges.append({"type": "BORDERS", "from": a, "to": b})
            if j < 3:
                b = cid_at[(d, j + 3)]
                edges.append({"type": "BORDERS", "from": a, "to": b})
            if d + 1 < n_duchies and j % 3 == 2:
                edges.append({"type": "BORDERS", "from": a, "to": cid_at[(d + 1, j - 2)]})
    return titles, edges, nodes


def pure():
    from db import religion, religion_catalog as rc, religion_geography as geo, war_catalog as wc
    from db import world_params

    # 0. catalog
    m, a = rc.CATALOG[MOON], rc.CATALOG[ATH]
    check("0 the Moon is live (not legacy)", not m["legacy"] and not m["secret_only"])
    check("0 atheism is secret_only but no longer legacy", a["secret_only"] and not a["legacy"])
    check("0 the Moon's divorce doctrine is 'easy' (user D5)", rc.doctrine(MOON, "divorce") == "easy",
          str(rc.doctrine(MOON, "divorce")))
    check("0 the wizard offers the Moon", MOON in [r["id"] for r in rc.wizard_religions()])
    check("0 the wizard payload carries the Moon card", MOON in [c["id"] for c in rc.wizard_payload()])
    check("0 the Moon is choosable; atheism is not a PUBLIC pick", MOON in rc.choosable_ids() and ATH not in rc.choosable_ids())
    old_ids = ({"rel_catholic", "rel_orthodox", "rel_sunni", "rel_jewish", "rel_norse", "rel_tengri",
                "rel_slavic", "rel_cathar", MOON} | set(rc.ALIASES))
    check("0 old-world loading: choosable_ids still holds everything it held", old_ids <= rc.choosable_ids())
    wr = {r["id"] for r in rc.world_religions()}
    check("0 old-world loading: world_religions still seeds the Moon and atheism nodes", {MOON, ATH} <= wr)
    check("0 atheism is the only secret-faith pick", rc.choosable_secret_ids() == {ATH}
          and [r["id"] for r in rc.wizard_secret_faiths()] == [ATH])
    check("0 kin_faiths of a Norse soul includes the Moon (a live pagan faith)", MOON in rc.kin_faiths("rel_norse"))
    from db import faith_policy as fp_
    check("0 closed stance: the Moon and atheism are closed faiths and omit 'enforce' from allowed_policies",
          fp_.is_closed_faith(MOON) and fp_.is_closed_faith(ATH)
          and fp_.allowed_policies(MOON) == ("tolerate", "encourage")
          and fp_.allowed_policies(CATH) == ("tolerate", "encourage", "enforce"))

    # 1. the map
    titles, edges, nodes = _synthetic_map()
    realm_counties = ["county_0", "county_1"]
    seen_moon = []
    for seed in range(1, 41):
        res = geo.paint(titles, edges, nodes, seed, "historical", CATH, set(), realm_counties)
        moon = sorted(t for t, r in res.items() if r == MOON and t.startswith("t_county_"))
        seen_moon.append(len(moon))
        again = geo.paint(titles, edges, nodes, seed, "historical", CATH, set(), realm_counties)
        if again != res:
            check("1 the map is deterministic per seed", False, f"seed {seed}")
            break
        if any(t in ("t_county_0", "t_county_1") for t in moon):
            check("1 the Moon never takes the realm's own counties", False, f"seed {seed}")
            break
    else:
        check("1 the map is deterministic per seed", True)
        check("1 the Moon never takes the realm's own counties", True)
    check("1 the Moon is POCKETS: 1-6 counties on every seed, never a homeland",
          min(seen_moon) >= 1 and max(seen_moon) <= 6, str(sorted(set(seen_moon))))
    check("1 the pockets are not all one size (the dice vary)", len(set(seen_moon)) >= 2, str(sorted(set(seen_moon))))
    mono = geo.paint(titles, edges, nodes, 3, "monoculture", CATH, set(), realm_counties)
    check("1 a one-faith world paints no Moon", MOON not in set(mono.values()))
    chaos_hits = 0
    for seed in range(1, 60):
        r = geo.paint(titles, edges, nodes, seed, "chaos", CATH, set(), realm_counties)
        chaos_hits += MOON in set(r.values())
    check("1 the 'chaos' pool can draw the Moon", chaos_hits > 0, str(chaos_hits))

    # 2. minority souls
    got_n = {religion.roll_faith("rel_norse", f"k{i}") for i in range(4000)}
    got_c = {religion.roll_faith(CATH, f"k{i}") for i in range(4000)}
    check("2 a minority soul under a pagan state can be of the Moon", MOON in got_n, str(sorted(got_n)))
    check("2 and under a Christian state never is", MOON not in got_c)
    dealt = {rc.heretic_secret_faith("rel_sunni", f"h{i}") for i in range(400)}
    check("2 a heretic outside Christendom can be dealt atheism", ATH in dealt, str(sorted(dealt)))
    check("2 a Catholic heretic is still dealt the Bogomil light",
          rc.heretic_secret_faith(CATH, "x") == "rel_cathar")

    # 3. war (a stub context: only faith_of / fervor_of are read)
    class Ctx:
        def __init__(self, f):
            self.f = f

        def faith_of(self, top):
            return self.f.get(top)

        def fervor_of(self, faith):
            return 90

    def valid(af, df):
        return bool(wc._valid_holy_war(None, Ctx({"A": af, "D": df}), "A", "D"))

    check("3 a Catholic holy war against the Moon is valid", valid(CATH, MOON))
    check("3 a Catholic holy war against atheism is valid (anathema)", valid(CATH, ATH))
    check("3 the Moon may raise one against a church that damns her", valid(MOON, CATH))
    check("3 atheism (secret_only) raises no holy war", not valid(ATH, CATH))

    # 4. the wizard
    base = {"world_name": "Probe", "player": {"capital_name": "Probeton"}}
    try:
        p = world_params.WorldGenParams.from_json(
            {**base, "player": {**base["player"], "secret_religion_id": ATH}})
        check("4 world_params accepts a player SECRET atheism", p.player.secret_religion_id == ATH)
    except Exception as exc:
        check("4 world_params accepts a player SECRET atheism", False, str(exc))
    for bad, why in ((CATH, "a non-secret faith"), ("rel_nonsense", "an unknown id")):
        try:
            world_params.WorldGenParams.from_json(
                {**base, "player": {**base["player"], "secret_religion_id": bad}})
            check(f"4 world_params refuses {why} as a secret faith", False)
        except ValueError:
            check(f"4 world_params refuses {why} as a secret faith", True)
    try:
        world_params.WorldGenParams.from_json(
            {**base, "player": {**base["player"], "religion_id": MOON}})
        check("4 world_params accepts the Moon as the public faith", True)
    except Exception as exc:
        check("4 world_params accepts the Moon as the public faith", False, str(exc))
    try:
        import worlds_api
        opts = worlds_api.wizard_options() if hasattr(worlds_api, "wizard_options") else None
    except Exception:
        opts = None
    if opts is not None:
        check("4 worlds_api options list the secret faiths apart",
              [r["id"] for r in opts.get("secret_religions", [])] == [ATH]
              and MOON in [r["id"] for r in opts["religions"]])
    src = open(os.path.join(_HERE, "population_engine.py"), encoding="utf-8").read()
    check("4 Cynical souls are still dealt atheism secretly (population_engine)",
          'if "Cynical" in c.visible_traits:\n            c.secret_religion_id = "rel_atheism"' in src)


def run(conn):
    import datetime as _dt
    from db import alliances, deeds, lieges, noble_travel as nt, econ
    from db import religion, religion_catalog as rc, religion_mechanics as rm, war_catalog as wc
    from db.placeholder_generator import insert_placeholder_char

    ph.wire(conn)
    deeds.configure(conn)
    rm.ensure_schema(conn)
    religion.ensure_religions(conn)
    religion._FAITH_CACHE.clear()
    pid = lieges.player_id(conn)

    courts, seen = [], set()
    for cid, f in rows(conn, "MATCH (c:Character)-[:HOLDS_TITLE]->(t:TitleNode), "
                             "(c)-[:LOCATED_IN]->(l:LocationNode) "
                             "WHERE coalesce(c.is_dead, false) = false "
                             "RETURN DISTINCT c.id, l.id ORDER BY c.id, l.id"):
        if cid != pid and f not in seen and all(c != cid for c, _f in courts):
            seen.add(f)
            courts.append((cid, f))
    check("5 setup: the world offers two NPC courts", len(courts) >= 2, str(len(courts)))
    if len(courts) < 2:
        return
    (lordA, fortA), (lordB, fortB) = courts[0], courts[1]

    def mint(tag, faith=CATH, secret=None, fort=fortA):
        _N[0] += 1
        cid = f"ch_frst{_N[0]:05x}"
        insert_placeholder_char(conn, cid, f"{tag} {_N[0]}", _dt.date(1030, 3, 1), "Male",
                                is_noble=True, roles=["Resident"])
        conn.execute("MATCH (c:Character {id: $c})-[r:LOCATED_IN]->(:LocationNode) DELETE r", {"c": cid})
        conn.execute("MATCH (c:Character {id: $c}), (l:LocationNode {id: $l}) CREATE (c)-[:LOCATED_IN]->(l)",
                     {"c": cid, "l": fort})
        religion.follow(conn, cid, faith)
        if secret:
            conn.execute("MATCH (c:Character {id: $c}), (r:ReligionNode {id: $r}) "
                         "CREATE (c)-[:SECRETLY_FOLLOWS]->(r)", {"c": cid, "r": secret})
        return cid

    def opinion_edge(a, b, score):
        conn.execute("MATCH (a:Character {id: $a}), (b:Character {id: $b}) "
                     "CREATE (a)-[:OPINION_OF {score: $s}]->(b)", {"a": a, "b": b, "s": score})

    def opinion(a, b):
        r = one(conn, "MATCH (a:Character {id: $a})-[r:OPINION_OF]->(b:Character {id: $b}) RETURN r.score",
                {"a": a, "b": b})
        return int(r[0]) if r else None

    def met(a, b):
        for x, y in ((a, b), (b, a)):
            conn.execute("MATCH (p:Character {id: $x}), (q:Character {id: $y}) CREATE (p)-[:HAS_MET]->(q)",
                         {"x": x, "y": y})

    def faith_of(cid):
        return religion.religion_of(conn, cid)[0]

    def secret_of(cid):
        return religion.secret_religion_of(conn, cid)

    # ---- 5. declaring
    # far-away fort for the knowers so the rite-of-reception housemate hit (6) cannot reach them
    X = mint("Unbeliever", CATH, secret=ATH)
    D = mint("Devout", CATH, fort=fortB)         # has an opinion edge toward X
    M = mint("Met", CATH, fort=fortB)            # only HAS_MET him
    S = mint("Stranger", CATH, fort=fortB)       # knows nothing of him
    F = mint("Fellow", ATH, fort=fortB)          # an unbeliever who knows him: no ire
    opinion_edge(D, X, 10)
    met(M, X)
    opinion_edge(F, X, 10)
    op0 = {k: opinion(k, X) for k in (D, M, S, F)}
    cath_vs_ath = religion.faith_term(conn, CATH, ATH)
    check("5 the Catholic faith term toward atheism is a real ire (< 0)", cath_vs_ath < 0, str(cath_vs_ath))
    r = rm.declare_faith(conn, X)
    check("5 declare_faith succeeds", r.get("ok") is True, str(r))
    check("5 the public edge is now atheism", faith_of(X) == ATH, str(faith_of(X)))
    check("5 the secret edge is gone", secret_of(X) is None)
    did = one(conn, "MATCH (c:Character {id: $c})-[:INVOLVED_IN]->(d:Deed) WHERE d.kind = 'faith_declared' "
                    "RETURN d.id ORDER BY d.id", {"c": X})
    check("5 the faith_declared deed is minted", bool(did))
    check("5 and the declarer knows it", bool(did) and bool(one(
        conn, "MATCH (c:Character {id: $c})-[:KNOWS_DEED]->(d:Deed {id: $d}) RETURN d.id",
        {"c": X, "d": did[0]})))
    check("5 the devout Catholic with an opinion of him drops by exactly the faith-term delta",
          opinion(D, X) == op0[D] + cath_vs_ath - religion.faith_term(conn, CATH, CATH),
          f"{op0[D]} -> {opinion(D, X)} (term {cath_vs_ath})")
    check("5 one who only HAS_MET him drops too", opinion(M, X) == cath_vs_ath, str(opinion(M, X)))
    check("5 a stranger does not move", opinion(S, X) is None)
    # an unbeliever's faith term toward a Catholic is the same anathema (seeded -25), so he WARMS to a
    # fellow when the man declares: no ire, the delta is the term he no longer owes
    check("5 a fellow unbeliever warms (no ire) by the same delta rule",
          opinion(F, X) == op0[F] + religion.faith_term(conn, ATH, ATH) - religion.faith_term(conn, ATH, CATH)
          and opinion(F, X) >= op0[F], f"{op0[F]} -> {opinion(F, X)}")
    r2 = rm.declare_faith(conn, X)
    check("5 a second declaration is refused (no secret left)", r2.get("ok") is False, str(r2))
    check("5 re-pricing the same change again moves nobody",
          religion.reprice_faith(conn, X, CATH, ATH) == 0 and opinion(D, X) == op0[D] + cath_vs_ath)

    # exposure first, then the declaration: charged once
    Y = mint("Exposed", CATH, secret=ATH)
    D2 = mint("Devout2", CATH, fort=fortB)
    opinion_edge(D2, Y, 0)
    moved = religion.reprice_faith(conn, Y, CATH, ATH)      # what a trial's exposure does
    after_exposure = opinion(D2, Y)
    check("5 an exposure re-prices the knower", moved == 1 and after_exposure == cath_vs_ath,
          f"{moved} {after_exposure}")
    rm.declare_faith(conn, Y)
    check("5 the declaration after an exposure does not charge twice", opinion(D2, Y) == after_exposure,
          str(opinion(D2, Y)))

    # ---- 6. the clergy's rite stands; the rite of reception re-prices
    Z = mint("Seeker", CATH)
    check("6 the clergy's conversion into atheism is still refused",
          rm.petition_why_not(conn, Z, "convert", ATH, require_clergy_near=False) == "no rite receives you into nothing")
    D3 = mint("Devout3", CATH, fort=fortB)
    opinion_edge(D3, Z, 0)
    res = rm._convert_player(conn, Z, CATH, "rel_sunni")
    want = religion.faith_term(conn, CATH, "rel_sunni") - religion.faith_term(conn, CATH, CATH)
    check("6 the rite of reception re-prices a knower by the new faith's term",
          (res.get("repriced") or 0) >= 1 and opinion(D3, Z) == want, f"{res} {opinion(D3, Z)} want {want}")

    # ---- 7. the realm
    tops = [r[0] for r in rows(conn, "MATCH (c:Character {id: $c})-[:HOLDS_TITLE]->(t:TitleNode) "
                                     "RETURN t.id ORDER BY t.id", {"c": lordB})]
    check("7 setup: a ruler who holds a title", bool(tops))
    if not tops:
        return
    top = tops[0]
    check("7 a Catholic ruler cannot make atheism the state faith", religion.set_state_faith(conn, top, ATH) is False
          and religion.state_religion_of_title(conn, top) != ATH)
    keep = faith_of(lordB)
    religion.follow(conn, lordB, ATH)
    res = rm.declare_realm_faith(conn, lordB)
    check("7 once he publicly professes it, the realm's state faith can be atheism",
          res.get("ok") is True and religion.state_religion_of_title(conn, top) == ATH, str(res))

    class Ctx:
        def faith_of(self, t):
            return {"A": CATH, "D": religion.state_religion_of_title(conn, top)}.get(t)

        def fervor_of(self, f):
            return 90

    check("7 a holy war against that realm is valid", bool(wc._valid_holy_war(conn, Ctx(), "A", "D")))
    from db import faith_policy as fp_
    ctids = [r[0] for r in rows(conn, "MATCH (c:Character {id: $c})-[:HOLDS_TITLE]->(t:TitleNode {tier: 'Count'}) "
                                      "RETURN t.id ORDER BY t.id", {"c": lordB})]
    if ctids:
        religion.follow(conn, lordB, MOON)
        r_enf = fp_.set_policy(conn, ctids[0], "enforce", lordB, 100)
        r_enc = fp_.set_policy(conn, ctids[0], "encourage", lordB, 100)
        r_tol = fp_.set_policy(conn, ctids[0], "tolerate", lordB, 100)
        check("7b a Sisters of the Moon ruler is refused 'enforce' on a county, while 'encourage' and 'tolerate' succeed",
              not r_enf.get("ok") and r_enf.get("reason") == fp_.CLOSED_ENFORCE_REFUSAL
              and r_enc.get("ok") and r_tol.get("ok"), f"{r_enf} {r_enc} {r_tol}")
    if keep:
        religion.follow(conn, lordB, keep)

    # ---- 8. the Faith map mode (rulers_api.build_faith_map): fogged like the Rulers window
    import rulers_api
    from db import realm_knowledge as rk, econ_step
    fm = rulers_api.build_faith_map(conn)
    counties, faiths = fm.get("counties") or {}, fm.get("faiths") or []
    check("8 the faith map answers counties and faiths", isinstance(counties, dict) and isinstance(faiths, list))
    check("8 the lord knows at least his own county's faith", len(counties) > 0, str(len(counties)))
    pid = rk.player_id(conn)
    sv = rk.survey_cached(conn, pid)
    tmap = econ_step._county_titles_map(conn)
    check("8 no county the lord does not know is shown",
          all(sv.tier(tmap[c]) >= rk.KNOWN for c in counties), "")
    check("8 every faith shown is a catalog faith and named in the key",
          all(f in rc.CATALOG for f in counties.values())
          and set(counties.values()) | set((fm.get("folk") or {}).values()) == {f["id"] for f in faiths}
          and all(f.get("symbol") and f.get("name") for f in faiths), str(faiths))


if __name__ == "__main__":
    sys.exit(main())
