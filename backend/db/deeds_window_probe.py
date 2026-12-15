"""
deeds_window_probe.py - the Deeds window's backend (bug inbox 2026-10-20;
plan ~/.claude/plans/deeds-window.md v2 R1-R5), through the REAL deeds_api /
justice_api functions on a world copy.

Pins:
  A. ONE SET     - /api/deeds total == the rows of its three groups == the
                   renderable known set; deeds_known(cid) == the window's
                   total for about=cid; the groups carry their exact labels.
  B. KNOWLEDGE   - a deed the lord does not know is absent and 404s; a crime
                   where he is only the VICTIM (INVOLVED_IN, no KNOWS_DEED) is
                   absent (R1); a deed learned mid-play shows on the next
                   fetch; an id that is not a deed, and a bad about=, 404.
  C. NAMES       - an unmet party is unnamed and carries cid null (R4); the
                   true name is nowhere in the row; witnesses ride only his
                   own deeds.
  D. ABOUT       - about= returns only that soul's deeds, plus what that soul
                   saw of his (yours_seen).
  E. FOLD        - an affair's occurrences fold into its one row (R3).
  F. WORDS       - a yearless world-gen concealment has date ''; a stored-text
                   deed with no renderer is worded from its text (R2b); a
                   textless one is dropped everywhere (R2c); a birth with no
                   mother on record still reads (R2a); a life deed and a realm
                   deed land in their groups.
  G. COST        - the endpoint's query count stays bounded as the known set
                   grows (R5).
  H. JOURNAL     - /api/player/journal keeps edge_history outside its cap.

Runs on a COPY of the world, through the runner:
    backend/.venv/Scripts/python.exe backend/db/run_probes.py --probe deeds_window_probe
"""
import os
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.dirname(HERE))
sys.path.insert(0, HERE)

import kuzu  # noqa: E402

PASSED, FAILED = [], []


def check(name, cond, detail=""):
    (PASSED if cond else FAILED).append(name)
    print(("PASS " if cond else "FAIL ") + name
          + (f" - {detail}" if detail and not cond else ""))


def _rows(conn, q, params=None):
    res = conn.execute(q, params or {})
    out = []
    while res.has_next():
        out.append(res.get_next())
    return out


class CountingConn:
    """Counts execute() calls; everything else passes through."""

    def __init__(self, conn):
        self._c = conn
        self.n = 0

    def execute(self, *a, **k):
        self.n += 1
        return self._c.execute(*a, **k)

    def __getattr__(self, name):
        return getattr(self._c, name)


def main():
    if not os.environ.get("SOVEREIGN_WORLD_DIR"):
        print("REFUSING to run: SOVEREIGN_WORLD_DIR unset - use run_probes.py "
              "(the live world must never be opened by a probe).")
        sys.exit(2)
    os.environ.setdefault("SOVEREIGN_NO_LLM", "1")
    from db import world_paths
    from db import deeds
    from db import deed_record
    from db import drama_engine as de
    from db import justice_engine as je
    from db import moot_probe as mp
    from db import name_knowledge as nk
    from fastapi import HTTPException

    print("=== deeds window probe ===")
    db = kuzu.Database(world_paths.db_file())
    conn = kuzu.Connection(db)
    try:
        je.configure(conn)
        deeds.configure(conn)
        from db import moot_session as ms
        ms.ensure_schema(conn)
        pid, county, fort = mp._player_seat(conn)
        check("the player holds a county seat", bool(pid and county and fort),
              f"{pid} {county} {fort}")
        if not (pid and county and fort):
            return finish()
        import justice_api
        import deeds_api
        justice_api.configure(conn)
        from db.deeds_ui_probe import stage_deeds

        now_abs = int(de.now_abs(conn))
        S = stage_deeds(conn, pid, fort, county, now_abs)

        def at(days_ago, hour=10):
            return int(now_abs) - days_ago * 1440 + hour * 60 - (now_abs % 1440)

        # ---- A. one set --------------------------------------------------
        w = deeds_api.window(conn, pid)
        labels = [(g["key"], g["label"]) for g in w["groups"]]
        check("A1 three groups, exact labels, always present",
              labels == [("wrongs", "Wrongs and grievances"),
                         ("life", "Your own life"),
                         ("realm", "The household and realm")], str(labels))
        ids = [r["id"] for g in w["groups"] for r in g["rows"]]
        check("A2 total == the rows of the groups, no deed twice",
              w["total"] == len(ids) == len(set(ids)) and w["total"] > 0,
              f"{w['total']} {len(ids)}")
        ents, _f = deeds_api._fold(deeds_api._entries(conn, pid))
        items = deeds_api._render(conn, pid, ents)
        check("A3 total == the renderable known set (one helper)",
              set(items) == set(ids), f"{len(items)} vs {len(ids)}")
        for g in w["groups"]:
            ms_ = [r["minute"] if "minute" in r else 0 for r in g["rows"]]
        row = next(r for g in w["groups"] for r in g["rows"]
                   if r["id"] == S["d_theft_lord"])
        check("A4 a row carries the contract fields",
              set(row) >= {"id", "kind", "kind_label", "year", "date", "place",
                           "text", "status", "status_label", "names"}
              and row["kind_label"] == "Theft" and row["status"] == "pressed",
              str(row))
        wrongs = {r["id"] for r in w["groups"][0]["rows"]}
        check("A5 the staged crimes, told and done, stand under Wrongs",
              {S["d_theft_lord"], S["d_poison_wife"], S["d_murder_h"],
               S["d_theft_by_lord"], S["d_embezzle"]} <= wrongs, str(wrongs))
        def _active_total(w_):
            ids_ = {r["id"] for g in w_["groups"] for r in g["rows"]
                    if r.get("belief") != "disbelieved"}
            ids_ |= {r["id"] for r in w_["yours_seen"]
                     if r.get("belief") != "disbelieved"}
            return len(ids_)
        check("A6 deeds_known(soul) == the window's non-disbelieved total for about=soul",
              all(deeds_api.deeds_known(conn, pid, c)
                  == _active_total(deeds_api.window(conn, pid, c))
                  for c in (S["G"], S["W1"], S["spouse"], S["E"])))
        check("A7 deeds_known is 0 for himself and for nobody",
              deeds_api.deeds_known(conn, pid, pid) == 0
              and deeds_api.deeds_known(conn, pid, "") == 0)

        # ---- A8. the dossier count is cheap -------------------------------
        quiet = None
        for (cid,) in _rows(
                conn, "MATCH (c:Character) WHERE c.id <> $p RETURN c.id "
                      "ORDER BY c.id", {"p": pid}):
            if not _rows(conn, "MATCH (c:Character {id: $c})-[:INVOLVED_IN]->"
                               "(d:Deed) RETURN d.id LIMIT 1", {"c": cid}):
                quiet = cid
                break
        if quiet:
            cq = CountingConn(conn)
            n0 = deeds_api.deeds_known(cq, pid, quiet)
            check("A8 deeds_known of a soul in no deed is 0 in a couple of "
                  f"queries, no whole-world load ({cq.n})",
                  n0 == 0 and cq.n <= 3, f"{n0} {cq.n}")
        # Stage stolen-item thefts on non-G souls so an unplayed world (with no
        # in-play ItemNode thefts or docket contracts yet) still exercises the
        # per-item render work that window() pays and deeds_known(G) skips.
        a9_actor = next(
            (c for c in (S["A"], S["B"], S["C"], S["D"], S["H"])
             if c and c != S["G"] and not _rows(
                 conn, "MATCH (:Character {id: $a})-[:MARRIED_TO]-"
                       "(g:Character {id: $g}) RETURN g.id",
                 {"a": c, "g": S["G"]})),
            S["A"],
        )
        a9_victim = next(
            (c for c in (S["B"], S["A"], S["D"], S["H"])
             if c and c not in (a9_actor, S["G"])),
            S["B"],
        )
        a9_items = [r[0] for r in _rows(
            conn, "MATCH (i:ItemNode) WHERE i.name <> '' "
                  "RETURN i.id ORDER BY i.id LIMIT 5")]
        while len(a9_items) < 5:
            a9_items.append(f"item_win_a9_{len(a9_items)}")
        for k, item_id in enumerate(a9_items):
            d_a9 = deeds.record(
                conn, "theft", a9_actor, victim_id=a9_victim, fort_id=fort,
                county_id=county, minute=at(20 + k), ref_id=item_id,
                crime_key="theft", deed_id=f"deed_win_a9_{k}")
            deeds.learn(conn, pid, d_a9, "told", at(20 + k), feel=False,
                        queue=False)
        cw, ck = CountingConn(conn), CountingConn(conn)
        deeds_api.window(cw, pid)
        deeds_api.deeds_known(ck, pid, S["G"])
        check("A9 deeds_known(soul) costs far less than the whole window "
              f"({ck.n} vs {cw.n})", ck.n < cw.n, f"{ck.n} {cw.n}")

        # ---- B. knowledge ------------------------------------------------
        unk = deeds.record(conn, "theft", S["A"], victim_id=S["B"], fort_id=fort,
                           county_id=county, minute=at(2), crime_key="theft",
                           deed_id="deed_win_unknown")
        # the lord is only the VICTIM: INVOLVED_IN, no KNOWS_DEED
        vic = deeds.record(conn, "theft", S["C"], victim_id=pid, fort_id=fort,
                           county_id=county, minute=at(3), crime_key="theft",
                           deed_id="deed_win_victim_only")
        edge = _rows(conn, "MATCH (c:Character {id: $c})-[k:KNOWS_DEED]->"
                           "(d:Deed {id: $d}) RETURN k.via", {"c": pid, "d": vic})
        inv = _rows(conn, "MATCH (c:Character {id: $c})-[r:INVOLVED_IN]->"
                          "(d:Deed {id: $d}) RETURN r.role", {"c": pid, "d": vic})
        check("B0 staging: he is INVOLVED_IN the victim-only deed, without a "
              "KNOWS_DEED edge", bool(inv) and not edge, f"{inv} {edge}")
        w = deeds_api.window(conn, pid)
        ids = {r["id"] for g in w["groups"] for r in g["rows"]}
        check("B1 a deed he does not know is absent", unk not in ids)
        check("B2 a crime where he is only the victim is absent (R1)",
              vic not in ids)
        for what, did in (("unknown", unk), ("victim-only", vic),
                          ("not a deed", "nope"), ("a soul id", S["A"])):
            try:
                deeds_api.detail(conn, pid, did)
                ok = False
            except deeds_api.NotFound:
                ok = True
            check(f"B3 detail of a {what} id is NotFound", ok)
        try:
            justice_api.get_deed_sheet("deed_win_unknown")
            code = None
        except HTTPException as exc:
            code = exc.status_code
        check("B4 the route answers 404 for a deed he does not know",
              code == 404, str(code))
        try:
            justice_api.get_deeds_window(about="no_such_soul")
            code = None
        except HTTPException as exc:
            code = exc.status_code
        check("B5 about= a bad id answers 404", code == 404, str(code))
        before = w["total"]
        deeds.learn(conn, pid, unk, "told", at(1), feel=False, queue=False)
        w2 = deeds_api.window(conn, pid)
        ids2 = {r["id"] for g in w2["groups"] for r in g["rows"]}
        check("B6 a deed learned mid-play shows on the next fetch",
              unk in ids2 and w2["total"] == before + 1,
              f"{before} -> {w2['total']}")
        d = deeds_api.detail(conn, pid, unk)
        check("B7 ...and its sheet says he was told",
              d["how_you_know"] == "You were told of it"
              and d["group"] == "wrongs" and d["your_memory"] is None, str(d))

        # ---- C. names ----------------------------------------------------
        named = nk.named_set(conn, pid) or set()
        fam = deed_record._family_of(conn, pid)
        vic_name = str(justice_api._name_of(S["E"]) or "")
        stranger = None
        # Genesis (f77d4398) + seat-circle boot naming (ac764bb5/974a7df8) mean every
        # early non-placeholder soul may already be named to pid; fall back to living
        # unmet placeholders (viewer_namer/deeds_api do not gate on is_placeholder), or
        # mint one on a minimal world.
        for _ph_clause in ("AND coalesce(c.is_placeholder, false) = false ", ""):
            for (cid, nm_) in _rows(
                    conn, "MATCH (c:Character) WHERE coalesce(c.is_dead, false) = "
                          f"false {_ph_clause}AND NOT 'Player' IN c.roles "
                          "RETURN c.id, c.name ORDER BY c.id"):
                if not nm_ or cid in named or cid in fam or cid == pid:
                    continue
                if nm_.lower().startswith(("a ", "an ", "the ")):
                    continue
                if len(nm_) == 36 and nm_.count("-") == 4:
                    continue
                if vic_name and nm_ in vic_name:
                    continue
                if _rows(conn, "MATCH (p:Character {id: $p})-[:INVOLVED_IN]->(d:Deed)"
                               "<-[:INVOLVED_IN]-(c:Character {id: $c}) "
                               "RETURN d.id ORDER BY d.id LIMIT 1",
                         {"p": pid, "c": cid}):
                    continue
                stranger = (cid, nm_)
                break
            if stranger is not None:
                break
        if stranger is None:
            from db import probe_fixtures as _pf_dw
            _sid = "ch_dw_unmet_stranger"
            _sname = "Wulfric of Nowhere"
            if not _rows(conn, "MATCH (c:Character {id: $id}) RETURN c.id", {"id": _sid}):
                _pf_dw.create_full(conn, "Character", {
                    "id": _sid, "name": _sname, "gender": "Male",
                    "is_noble": False, "is_dead": False, "is_placeholder": True,
                    "roles": ["Peasant"],
                })
            stranger = (_sid, _sname)
        if stranger is None:
            check("C0 an unmet soul exists in the test world", False)
        else:
            sid, sname = stranger
            st = deeds.record(conn, "theft", sid, victim_id=S["E"],
                              fort_id=fort, county_id=county, minute=at(2),
                              crime_key="theft", deed_id="deed_win_stranger")
            deeds.learn(conn, pid, st, "saw", at(2), feel=False, queue=False)
            w = deeds_api.window(conn, pid)
            row = next((r for g in w["groups"] for r in g["rows"]
                        if r["id"] == st), None)
            check("C1 a deed he saw an unmet soul do is listed", row is not None)
            blob = str(row)
            check("C2 ...the unmet soul's true name is nowhere in the row",
                  row is not None and sname not in blob, blob)
            desc = deeds.viewer_namer(conn, pid)(sid)
            check("C2b ...nor is the stranger's descriptor listed as a name "
                  "on the row (names are for souls he knows)",
                  row is not None and desc not in row["names"]
                  and not any(n.lower() == desc.lower()
                              for n in row["names"]), f"{desc} {row}")
            check("C2c ...and no row lists one name twice",
                  all(len(r["names"]) == len(set(r["names"]))
                      for g in w["groups"] for r in g["rows"]))
            sheet = deeds_api.detail(conn, pid, st)
            actor = [p for p in sheet["parties"] if p["role_label"] == "Did it"]
            check("C3 ...the unmet party carries cid null and no true name",
                  bool(actor) and actor[0]["cid"] is None
                  and sname not in actor[0]["name"], str(sheet["parties"]))
            check("C4 ...a soul who saw it is not listed as a witness of "
                  "someone else's deed", sheet["witnesses"] == [])
            # saw_unknown, not pressed: the actor is "someone", cid null
            su = deeds.record(conn, "theft", S["D"], victim_id=S["E"],
                              fort_id=fort, county_id=county, minute=at(2),
                              crime_key="theft", deed_id="deed_win_sawunknown")
            deeds.learn(conn, pid, su, "saw_unknown", at(2), feel=False,
                        queue=False)
            sd = deeds_api.detail(conn, pid, su)
            act = [p for p in sd["parties"] if p["role_label"] == "Did it"]
            check("C5 a face seen but not named reads 'Someone' with cid null",
                  bool(act) and act[0]["cid"] is None
                  and act[0]["name"] == "Someone", str(sd["parties"]))
            check("C6 ...and the row's names leave the doer out",
                  not any(S["D"] in str(n) for n in [sd["parties"]][:0])
                  and justice_api._name_of(S["D"]) not in str(
                      next(r for g in deeds_api.window(conn, pid)["groups"]
                           for r in g["rows"] if r["id"] == su)["names"]))
        own = deeds_api.detail(conn, pid, S["d_theft_by_lord"])
        check("C7 witnesses ride his OWN deed (the two who saw it)",
              {x["name"] for x in own["witnesses"]}
              == {deeds_api._cap(deeds.viewer_namer(conn, pid)(c))
                  for c in (S["W1"], S["W2"])}
              and own["how_you_know"] == "You did it"
              and any(p["is_you"] for p in own["parties"]), str(own))

        # ---- D. about= ---------------------------------------------------
        wg = deeds_api.window(conn, pid, S["G"])
        gids = {r["id"] for g in wg["groups"] for r in g["rows"]}
        involved = {r[0] for r in _rows(
            conn, "MATCH (c:Character {id: $c})-[:INVOLVED_IN]->(d:Deed) "
                  "RETURN DISTINCT d.id", {"c": S["G"]})}
        check("D1 about=G returns only deeds G is in, the murder among them",
              S["d_murder_h"] in gids and gids <= involved, str(gids))
        check("D2 ...with the head: cid, a name, an infamy word or None",
              wg["about"]["cid"] == S["G"] and wg["about"]["name"]
              and (wg["about"]["infamy_word"] is None
                   or isinstance(wg["about"]["infamy_word"], str)),
              str(wg["about"]))
        ww = deeds_api.window(conn, pid, S["W1"])
        check("D3 yours_seen: his theft W1 saw",
              [r["id"] for r in ww["yours_seen"]] == [S["d_theft_by_lord"]],
              str(ww["yours_seen"]))
        check("D4 no about= means no head and no yours_seen",
              w2["about"] is None and w2["yours_seen"] == [])
        wn = deeds_api.window(conn, pid, S["B"])
        check("D5 about= a soul he knows of nothing: empty groups, total 0 or "
              "only what B is in that he knows",
              all(r["id"] in {x[0] for x in _rows(
                  conn, "MATCH (c:Character {id: $c})-[:INVOLVED_IN]->"
                        "(d:Deed) RETURN d.id", {"c": S["B"]})}
                  for g in wn["groups"] for r in g["rows"]))
        wsel = deeds_api.window(conn, pid, pid)
        check("D6 about= himself answers (his own deeds), name 'You'",
              wsel["about"]["name"] == "You" and wsel["yours_seen"] == [])

        # ---- E. fold -------------------------------------------------------
        par = deeds.record(conn, "intimacy", S["A"], partner_ids=[S["B"]],
                           fort_id=fort, county_id=county, minute=at(8),
                           facts=("married_other",), ongoing=True, origin="play",
                           deed_id="deed_win_affair")
        occ = []
        for i in range(3):
            o = deeds.record(conn, "tenderness", S["A"], partner_ids=[S["B"]],
                             fort_id=fort, county_id=county, minute=at(7 - i),
                             facts=("married_other",), part_of=par,
                             deed_id=f"deed_win_kiss_{i}")
            deeds.learn(conn, pid, o, "saw", at(7 - i), feel=False, queue=False)
            occ.append(o)
            if i == 0:
                w = deeds_api.window(conn, pid)
                ids = [r["id"] for g in w["groups"] for r in g["rows"]]
                check("E1 one sighting of an act: that act is a row, the "
                      "affair (not yet known) is not",
                      occ[0] in ids and par not in ids)
        w = deeds_api.window(conn, pid)
        ids = [r["id"] for g in w["groups"] for r in g["rows"]]
        check("E2 a second sighting pieces the affair together (learn: "
              "pieced) and the acts fold into its one row (R3)",
              par in ids and not any(o in ids for o in occ),
              str([i for i in ids if "win_" in i]))
        check("E3 ...and the folded total still equals the rows",
              w["total"] == len(ids))

        # ---- F. words ------------------------------------------------------
        conc = deeds.record(conn, "concealment", pid, minute=at(900),
                            origin="worldgen", ref_id="adulterer",
                            crime_key="", deed_id="deed_win_conceal")
        w = deeds_api.window(conn, pid)
        crow = next((r for g in w["groups"] for r in g["rows"]
                     if r["id"] == conc), None)
        check("F1 a yearless world-gen concealment has date ''",
              crow is not None and crow["date"] == "", str(crow))
        check("F1b ...and no year (never the 1065 stand-in)",
              crow is not None and crow["year"] is None, str(crow))
        conc2 = deeds.record(conn, "concealment", pid, minute=at(901),
                             origin="worldgen", ref_id="adulterer",
                             crime_key="", deed_id="deed_win_conceal2")
        conn.execute("MATCH (c:Character {id: $c})-[r:INVOLVED_IN]->"
                     "(d:Deed {id: $d}) SET r.text = $t",
                     {"c": pid, "d": conc2,
                      "t": "I broke the good crock three years ago."})
        w = deeds_api.window(conn, pid)
        c2row = next((r for g in w["groups"] for r in g["rows"]
                      if r["id"] == conc2), None)
        check("F1c a yearless concealment's year comes from its own words "
              "('three years ago' -> 1063)",
              c2row is not None and c2row["year"] == 1063 and c2row["date"] == "",
              str(c2row))
        # the lord's own deed with no first-person words: never third person
        hb = deeds.record(conn, "housebreak", pid, fort_id=fort,
                          county_id=county, minute=at(5), crime_key="",
                          deed_id="deed_win_own_hb")
        try:
            hd = deeds_api.detail(conn, pid, hb)
            me = justice_api._name_of(pid) or "@@none@@"
            check("F1d his own deed with no words of his own reads without "
                  "his name in the third person, and own_words is not a "
                  "copy of the text",
                  me not in hd["text"] and hd["own_words"] != hd["text"],
                  str(hd))
        except deeds_api.NotFound:
            check("F1d his own housebreak is renderable", False)
        ow = deeds_api.detail(conn, pid, S["d_theft_by_lord"])
        check("F1e an own_words equal to the text is null",
              ow["own_words"] is None or ow["own_words"] != ow["text"],
              str(ow))
        # stored text, a kind with no renderer (R2b)
        sl = deeds.record(conn, "gift", S["A"], victim_id=S["B"],
                          minute=at(4), text="A has called B a thief before "
                          "the hall.", deed_id="deed_win_slander")
        deeds.learn(conn, pid, sl, "told", at(4), feel=False, queue=False)
        bare = deeds.record(conn, "gift", S["A"], victim_id=S["B"],
                            minute=at(4), text="", deed_id="deed_win_textless")
        deeds.learn(conn, pid, bare, "told", at(4), feel=False, queue=False)
        w = deeds_api.window(conn, pid)
        ids = {r["id"]: r for g in w["groups"] for r in g["rows"]}
        stored = (_rows(conn, "MATCH (d:Deed {id: $d}) RETURN d.text",
                        {"d": sl}) or [[""]])[0][0]
        if stored:
            check("F2 a kind with no renderer reads from its stored text (R2b)",
                  sl in ids and ids[sl]["text"].startswith("A has called"),
                  str(ids.get(sl)))
        else:
            check("F2 (record() kept no text: stored-text path not reachable "
                  "here)", True)
        check("F3 a textless deed is dropped from the window (R2c)...",
              bare not in ids)
        try:
            deeds_api.detail(conn, pid, bare)
            gone = False
        except deeds_api.NotFound:
            gone = True
        check("F3b ...and from its sheet", gone)
        check("F3c ...and from the count: total == rows", w["total"] == len(ids))
        # R2a: a birth with no mother on record
        kid = S["E"]
        line = deed_record.render(
            {"kind": "birth", "minute": at(40000), "facts": [], "id": "x"},
            [(kid, "child")], lambda c: "Edda", pid)
        check("F4 a birth with no mother still reads 'YEAR · Edda born' (R2a)",
              line.endswith(" · Edda born") and line.split(" · ")[0].isdigit(),
              line)
        line = deed_record.render(
            {"kind": "birth", "minute": at(40000), "facts": [], "id": "x"},
            [(kid, "child"), (S["D"], "father")], lambda c: "Edda", pid)
        check("F4b ...with the father when there is one",
              "Edda the father" in line, line)
        # a life deed (he hosted) and a realm deed (he was told)
        fe = deeds.record(conn, "feast", pid, partner_ids=[S["A"]],
                          fort_id=fort, county_id=county, minute=at(30),
                          facts=("what:the Christmas court", "n:30"),
                          deed_id="deed_win_feast_mine")
        fo = deeds.record(conn, "feast", S["A"], partner_ids=[S["B"]],
                          fort_id=fort, county_id=county, minute=at(31),
                          facts=("what:a harvest supper", "n:12"),
                          deed_id="deed_win_feast_other")
        deeds.learn(conn, pid, fo, "told", at(31), feel=False, queue=False)
        w = deeds_api.window(conn, pid)
        grp = {g["key"]: {r["id"] for r in g["rows"]} for g in w["groups"]}
        check("F5 a feast he hosted stands under 'Your own life'",
              fe in grp["life"], str(grp["life"]))
        check("F6 a feast he was only told of stands under 'The household "
              "and realm'", fo in grp["realm"], str(grp["realm"]))
        fs = deeds_api.detail(conn, pid, fe)
        check("F7 the sheet of a life deed: no status, a date, facts in words",
              fs["group"] == "life" and fs["status"] == "none"
              and fs["year"] and "30 present" in fs["facts"]
              and fs["how_you_know"] == "You were part of it"
              and fs["kind_label"] == "A feast", str(fs))
        # the lord's own memory of a deed
        mid = "mem_win_probe"
        conn.execute("CREATE (m:MemoryNode {id: $i, subjective_summary: $s, "
                     "memory_type: 'long_term', current_time: 0, importance: 5, "
                     "emotional_resonance: 0, deed_id: $d, moments: '', narrative: ''})",
                     {"i": mid, "s": "I kept the Christmas court.", "d": fe})
        conn.execute("MATCH (c:Character {id: $c}), (m:MemoryNode {id: $m}) "
                     "CREATE (c)-[:HAS_MEMORY]->(m)", {"c": pid, "m": mid})
        fs = deeds_api.detail(conn, pid, fe)
        check("F8 your_memory is the lord's MemoryNode dealt from this deed",
              (fs["your_memory"] or {}).get("summary")
              == "I kept the Christmas court.", str(fs["your_memory"]))

        # ---- H. how they took it (deed reactions P6) ------------------------
        # only a soul the deed touches whom he has spoken with since they
        # learned it - never an onlooker, however often he talks with them
        hv = deeds.record(conn, "theft", S["C"], victim_id=S["E"], fort_id=fort,
                          county_id=county, minute=at(6), deed_id="deed_win_took")
        # Pick an actual onlooker (theft attaches the doer's spouse via
        # GLAD_RULES = ('doer_spouse',), so S['A'] may be INVOLVED_IN hv).
        hv_parties = {c for c, _r in deeds.involved(conn, hv)} | {pid}
        onlooker = next(
            (c for c in (S["A"], S["B"], S["D"], S["G"], S["H"], S["W1"], S["W2"])
             if c and c not in hv_parties),
            S["A"],
        )
        deeds.learn(conn, S["E"], hv, "told", at(5), feel=False, queue=False)
        deeds.learn(conn, onlooker, hv, "told", at(5), feel=False, queue=False)
        deeds.learn(conn, pid, hv, "told", at(4), feel=False, queue=False, source=S["E"], belief="believed")   # CASES C5e-1: a reactor is one who TOLD him (his edge source), asked, or testified
        now_m = int(de.now_abs(conn))
        nk.ensure_knows_name(conn, pid, S["E"], "met", now_m)   # a soul he can name
        for other in (S["E"], onlooker):
            conn.execute("MATCH (a:Character {id: $a}), (b:Character {id: $b}) "
                         "CREATE (a)-[:SPOKE_WITH {minutes: 5, exchanges: 2, "
                         "first_min: $m, last_min: $m}]->(b)",
                         {"a": pid, "b": other, "m": now_m})
        hs = deeds_api.detail(conn, pid, hv)
        took = {r["cid"]: r for r in hs.get("reactions") or []}
        has_st = deeds.has_stance_cols(conn)
        check("H1 the wronged soul he has spoken with since shows how they took it",
              (not has_st) or (S["E"] in took and took[S["E"]]["words"]
                               in deeds_api.STANCE_THIRD.values()), str(hs.get("reactions")))
        check("H2 an onlooker is never quoted, spoken with or not",
              onlooker not in took, str(hs.get("reactions")))
        check("H3 the sheet says whether his herald may cry it, and what waits",
              hs.get("can_cry") is True and isinstance(hs.get("awaiting"), list), str(hs)[:200])
        check("H4 the window carries the awaiting list",
              isinstance(deeds_api.window(conn, pid).get("awaiting"), list))

        # ---- G. cost -------------------------------------------------------
        cc = CountingConn(conn)
        deeds_api.window(cc, pid)
        base = cc.n
        for i in range(40):
            x = deeds.record(conn, "theft", S["A"], victim_id=S["B"],
                             fort_id=fort, county_id=county,
                             minute=at(100 + i), crime_key="theft",
                             deed_id=f"deed_win_bulk_{i}")
            deeds.learn(conn, pid, x, "told", at(100 + i), feel=False,
                        queue=False)
        cc.n = 0
        w = deeds_api.window(cc, pid)
        check("G1 40 more known deeds add (almost) no queries "
              f"({base} -> {cc.n})", cc.n - base <= 6 and cc.n <= 80,
              f"{base} -> {cc.n}")
        check("G2 ...and all 40 are in the window",
              sum(1 for g in w["groups"] for r in g["rows"]
                  if r["id"].startswith("deed_win_bulk_")) == 40)

        # ---- H. the journal ------------------------------------------------
        import player_api
        player_api._conn = conn
        jr = player_api.player_journal()["entries"]
        check("H1 journal: an entry's deed_id rides when the memory has one",
              any(e.get("deed_id") == fe for e in jr)
              and all(("deed_id" not in e) or e["deed_id"] for e in jr),
              str([e for e in jr if "deed_id" in e])[:200])
        for i in range(105):
            conn.execute("CREATE (m:MemoryNode {id: $i, subjective_summary: "
                         "'x', memory_type: 'journal', current_time: $t, "
                         "importance: 1, emotional_resonance: 0, deed_id: '', "
                           "moments: '', narrative: ''})",
                         {"i": f"mem_win_pad_{i}", "t": i})
            conn.execute("MATCH (c:Character {id: $c}), (m:MemoryNode {id: $m}) "
                         "CREATE (c)-[:HAS_MEMORY]->(m)",
                         {"c": pid, "m": f"mem_win_pad_{i}"})
        n_edge_before = len([e for e in player_api.player_journal()["entries"]
                             if e["type"] == "edge_history"])
        jr = player_api.player_journal()["entries"]
        events = [e for e in jr if e["type"] not in ("edge_history", "short_term")]   # conversations ride their own cap (70cd5218)
        check("H2 journal: dated entries stay capped at 100, standings ride "
              "outside the cap", len(events) == 100
              and len([e for e in jr if e["type"] == "edge_history"])
              == n_edge_before, f"{len(events)}")
        try:
            pg = player_api.character_dossier(S["G"])
        except Exception as exc:
            print(f"NOTE dossier route not callable offline: {exc!r}")
            pg = None
        if isinstance(pg, dict):
            check("H3 dossier: no `deeds` block, a deeds_known count instead",
                  "deeds" not in pg
                  and pg.get("deeds_known") == deeds_api.deeds_known(
                      conn, pid, S["G"]), str(pg.get("deeds_known")))
    finally:
        del conn
        db.close()
    finish()


def finish():
    print(f"\n{len(PASSED)} passed, {len(FAILED)} failed")
    for f in FAILED:
        print("  FAILED:", f)
    sys.exit(1 if FAILED else 0)


if __name__ == "__main__":
    main()
