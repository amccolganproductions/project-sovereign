"""
deeds_book_probe.py - the Deeds book's server (deeds book P1-A, "send what
exists"; plan ~/.claude/plans/deeds-book-build.md), through the REAL
deeds_api / justice_api functions on a world copy.

Pins:
  A. FOG         - a deed the lord does not know (with a case on it) changes no
                   field of /api/deeds, /api/deeds?about= or /api/deeds/people.
  B. TALE        - a tale (rumour deed) and a true deed of the same kind and
                   cast give identical rows apart from ids and dates, and add
                   the same bar and the same weight.
  C. HIDDEN DOER - a deed seen done by a face he cannot name raises no bar, and
                   no count, under its real doer.
  D. CASES       - a case the lord does not know marks no row (case_id empty,
                   standing all zero); one he knows does, by the /known rule.
  E. DISBELIEVED - a deed he holds disbelieved adds no weight.
  F. OLD KEYS    - every old key of a row is still there with its old value
                   (status / status_label equal _deed_status on the raw case).
  G. STANDING    - looked / charged / end / label for the staged fixtures; the
                   label is '' when nothing was done, never 'Unpressed'.
  H. PEOPLE      - the lord is row 0; groups; names only for souls he can name;
                   bars, weight, in_hand, the route.
  I. PART        - about= rows say did / suffered / knows.
  J. KINDS       - WRONG_KINDS is derived and loses nothing of the old list.
  K. ACCUSE      - a deed older than the 300th known can still be pressed
                   (accusable_deeds only_id).

Runs on a COPY of the world, through the runner:
    backend/.venv/Scripts/python.exe backend/db/run_probes.py --probe deeds_book_probe
"""
import json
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


def blob(x):
    return json.dumps(x, sort_keys=True, default=str)


def main():
    if not os.environ.get("SOVEREIGN_WORLD_DIR"):
        print("REFUSING to run: SOVEREIGN_WORLD_DIR unset - use run_probes.py "
              "(the live world must never be opened by a probe).")
        sys.exit(2)
    os.environ.setdefault("SOVEREIGN_NO_LLM", "1")
    from db import world_paths
    from db import deeds
    from db import drama_engine as de
    from db import justice_engine as je
    from db import moot_probe as mp
    from db import name_knowledge as nk
    from db import rumours

    print("=== deeds book probe ===")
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
        import cases_api
        import deeds_api
        import justice_api
        import player_api
        justice_api.configure(conn)
        cases_api.configure(conn)
        player_api._conn = conn
        from db.deeds_ui_probe import stage_deeds

        now_abs = int(de.now_abs(conn))
        S = stage_deeds(conn, pid, fort, county, now_abs)

        def at(days_ago, hour=10):
            return int(now_abs) - days_ago * 1440 + hour * 60 - (now_abs % 1440)

        def rows_of(w):
            return {r["id"]: r for g in w["groups"] for r in g["rows"]}

        def person(p, cid):
            return next((x for x in p["people"] if x["cid"] == cid), None)

        # ---- F0. a doom he was never told of marks nothing (review 11-26) ----
        _pw = justice_api._case_of_deed(conn, S["d_poison_wife"])
        _r0 = rows_of(deeds_api.window(conn, pid))[S["d_poison_wife"]]
        check("F00 a doom on a deed he holds, never told to him, shows no case, "
              "no end and no doom in the old label",
              _r0["case_id"] == "" and _r0["standing"]["end"] == ""
              and _r0["status"] == "unpressed", str(_r0))
        je.mark_lord_told(conn, _pw["id"], 1)

        # ---- F. old keys (before anything else is staged) -----------------
        w = deeds_api.window(conn, pid)
        rows = rows_of(w)
        today = justice_api._today_ord()
        next_moot = justice_api._next_moot_day(today, justice_api._now_abs())
        OLD = {"id", "kind", "kind_label", "year", "date", "place", "text",
               "status", "status_label", "names"}
        NEW = {"case_id", "case_state", "severity", "belief", "learned_min",
               "via", "standing", "head", "family", "tier"}
        _LEADS = ("You know that ", "You were told that ", "You saw ",
                  "A letter told you that ", "You found signs that ",
                  "You have pieced together that ")
        check("F0 every row has a head with no how-I-know lead, and a tier 0..3",
              all(r.get("head") and not r["head"].startswith(_LEADS)
                  and r.get("tier") in (0, 1, 2, 3) for r in rows.values()),
              str([(r.get("head"), r.get("tier")) for r in rows.values()
                   if not r.get("head") or r["head"].startswith(_LEADS)][:3]))
        check("F1 every row keeps every old key and gains the new ones",
              all(set(r) >= OLD | NEW for r in rows.values()),
              str([sorted((OLD | NEW) - set(r)) for r in rows.values()][:2]))
        bad = []
        for did, r in rows.items():
            dd = deeds.get(conn, did)
            raw = justice_api._case_of_deed(conn, did)
            kc, hid = (justice_api.case_view(
                conn, pid, raw, None, deeds_api.viewer_namer(conn, pid))
                if raw else (None, False))
            if raw and kc is None:          # a case he does not know words nothing
                d2 = dict(dd)
                if hid:
                    d2["punishment"], d2["absolved"] = "", False
                key, label = justice_api._deed_status(d2, None, next_moot, today)
            else:
                key, label = justice_api._deed_status(dd, raw, next_moot, today)
            if (r["status"], r["status_label"]) != (key, label):
                bad.append((did, r["status"], r["status_label"], key, label))
        check("F2 status / status_label are _deed_status on the case HE KNOWS, "
              "for every row", not bad, str(bad[:3]))
        pins = {S["d_theft_lord"]: ("pressed", "Pressed"),
                S["d_poison_wife"]: ("doomed",
                                     "Doomed: pay bot to the wronged"),
                S["d_murder_h"]: ("church", "Before the church court"),
                S["d_embezzle"]: ("shire", "Before the shire"),
                S["d_tender"]: ("none", ""),
                S["d_dice_d"]: ("unpressed", "Unpressed")}
        got = {d: (rows[d]["status"], rows[d]["status_label"]) for d in pins}
        check("F3 the old labels stand on the staged rows",
              all(got[d][0] == k and got[d][1].startswith(lab)
                  for d, (k, lab) in pins.items()), str(got))
        det = deeds_api.detail(conn, pid, S["d_theft_lord"])
        check("F4 the sheet keeps its old keys and gains the new",
              {"status", "status_label", "belief", "belief_words", "told_by",
               "can_look_into", "can_cry", "reactions", "parties"} <= set(det)
              and {"case_id", "case_state", "severity", "learned_min", "via",
                   "standing", "officer_name", "due_day"} <= set(det), str(sorted(det)))

        # ---- J. wrongs from the law --------------------------------------
        old_wrongs = {
            "theft", "embezzlement", "cheating", "debt_default", "perjury",
            "bribery", "murder", "poison", "bite", "assault", "duel_slaying",
            "intimacy", "tenderness", "self_pleasure", "complicity",
            "trespass", "housebreak", "concealment", "slander", "affair_ended",
            "plot_begun", "conspired", "pledged"}
        check("J1 WRONG_KINDS keeps every kind of the old hand list",
              old_wrongs <= deeds_api.WRONG_KINDS,
              str(old_wrongs - deeds_api.WRONG_KINDS))
        check("J2 ...and names the kinds the law names (extortion, a false "
              "witness, an unlawful arrest)",
              {"extorted", "false_witness", "unjust_arrest"}
              <= deeds_api.WRONG_KINDS)

        # ---- G. standing --------------------------------------------------
        st = {d: rows[d]["standing"] for d in rows}
        s1 = st[S["d_theft_lord"]]
        check("G1 a case he pressed: charged 1, no end, the moot's own words",
              rows[S["d_theft_lord"]]["case_id"] == S["case_theft_lord"]
              and rows[S["d_theft_lord"]]["case_state"] == "accused"
              and s1["charged"] == 1 and s1["end"] == ""
              and s1["label"].startswith("Pressed"), str(s1))
        s2 = st[S["d_poison_wife"]]
        check("G2 a doomed case: heard (2), end doomed, the doom's words",
              s2["charged"] == 2 and s2["end"] == "doomed"
              and s2["label"] == "Doomed: pay bot to the wronged", str(s2))
        s3 = st[S["d_embezzle"]]
        check("G3 bound over to the shire: charged 1",
              s3["charged"] == 1 and s3["label"] == "Before the shire", str(s3))
        zero = {"looked": 0, "charged": 0, "end": "", "label": ""}
        check("G4 nothing done: all zero and the label EMPTY (a tenderness, "
              "a theft nobody pressed, a grievance he was not told of)",
              st[S["d_tender"]] == zero and st[S["d_dice_d"]] == zero
              and st[S["d_theft_by_lord"]] == zero
              and rows[S["d_theft_by_lord"]]["case_id"] == "",
              str([st[S["d_tender"]], st[S["d_dice_d"]],
                   st[S["d_theft_by_lord"]]]))
        check("G5 no standing ever reads 'Unpressed'",
              all(s["label"] != "Unpressed" for s in st.values()))
        spots = set(sum(justice_api._player_counties(pid, conn), []))
        nm = deeds_api.viewer_namer(conn, pid)
        mism = []
        for did, r in rows.items():
            raw = justice_api._case_of_deed(conn, did)
            if not raw or raw["state"] not in justice_api._INFO_STATES:
                want = False
            elif raw["state"] in ("settled", "moot"):
                # its outcome reached him: told, a party, its inquirer, his own doom
                want = bool(justice_api.case_view(conn, pid, raw, spots, nm)[0])
            else:
                want = bool(cases_api._known_row(conn, pid, raw["id"], spots, nm))
            if want != bool(r["case_id"]):
                mism.append((did, want, r["case_id"]))
        check("G6 a row carries a case exactly when the /known rule (or "
              "lord_told for a settled one) knows it", not mism, str(mism))
        r1 = rows[S["d_theft_lord"]]
        check("G7 severity, via, learned minute and belief ride the row",
              r1["severity"] == 3 and r1["via"] == "told"
              and r1["learned_min"] == at(2) and r1["belief"] == "heard",
              str({k: r1[k] for k in ("severity", "via", "learned_min",
                                      "belief")}))
        check("G8 his own deed: certain, no edge minute needed",
              rows[S["d_theft_by_lord"]]["belief"] == "certain"
              and rows[S["d_theft_by_lord"]]["via"] == "did")

        # ---- D. a case he does not know marks no row -----------------------
        E, B, A, Cc, Dd = S["E"], S["B"], S["A"], S["C"], S["D"]
        W1, W2 = S["W1"], S["W2"]
        cov = deeds.record(conn, "theft", A, victim_id=B, fort_id=fort,
                           county_id=county, minute=at(3), crime_key="theft",
                           deed_id="deed_book_covert")
        deeds.learn(conn, pid, cov, "told", at(3), feel=False, queue=False)
        oc = je.open_inquiry(conn, cov, investigator_cid=Cc, opened_by=Cc,
                             minute=at(3))
        own = deeds.record(conn, "theft", pid, victim_id=E, fort_id=fort,
                           county_id=county, minute=at(4), crime_key="theft",
                           deed_id="deed_book_own_covert")
        oc2 = je.open_inquiry(conn, own, investigator_cid=W1, opened_by=W1,
                              minute=at(4))
        known_inq = deeds.record(conn, "theft", Dd, victim_id=E, fort_id=fort,
                                 county_id=county, minute=at(5),
                                 crime_key="theft",
                                 deed_id="deed_book_known_inquiry")
        deeds.learn(conn, pid, known_inq, "told", at(5), feel=False,
                    queue=False)
        oc3 = je.open_inquiry(conn, known_inq, investigator_cid=S["spouse"],
                              opened_by=pid, minute=at(5))
        check("D0 staging: three inquiries opened",
              bool(oc.get("ok") and oc2.get("ok") and oc3.get("ok")),
              str((oc, oc2, oc3)))
        w = deeds_api.window(conn, pid)
        rows = rows_of(w)
        zero = {"looked": 0, "charged": 0, "end": "", "label": ""}
        check("D1 an inquiry by another soul he was never told of marks no "
              "row: case_id empty, standing all zero",
              rows[cov]["case_id"] == "" and rows[cov]["case_state"] == ""
              and rows[cov]["standing"] == zero, str(rows[cov]))
        check("D2 ...nor does one into his OWN crime (a culprit lord is not "
              "shown the inquiry)",
              rows[own]["case_id"] == "" and rows[own]["standing"] == zero,
              str(rows[own]))
        # the OLD keys are left as they were (deeds_ui_probe pins them): they
        # still read the raw case, so a covert inquiry shows in them
        print(f"NOTE old status of the covert rows (not gated, by order): "
              f"{rows[cov]['status_label']!r} / {rows[own]['status_label']!r}")
        k = rows[known_inq]
        check("D3 an inquiry he opened marks the row: case, looked 1, "
              "'Under inquiry', nobody charged",
              k["case_id"] and k["case_state"] == "inquiry"
              and k["standing"] == {"looked": 1, "charged": 0, "end": "",
                                    "label": "Under inquiry"}, str(k))
        sheet = deeds_api.detail(conn, pid, cov)
        check("D4 the sheet of the covert one says nothing of it either",
              sheet["case_id"] == "" and sheet["standing"] == zero
              and sheet["officer_name"] == "", str(sheet["standing"]))
        sheet = deeds_api.detail(conn, pid, known_inq)
        check("D5 the sheet of the known one carries its case",
              sheet["case_id"] == k["case_id"]
              and sheet["standing"]["looked"] == 1, str(sheet["standing"]))
        nm0 = deeds_api.viewer_namer(conn, pid)
        off, due = deeds_api._officer_on(
            [{"state": "running", "kind": "inquire", "case_id": "c1",
              "officer_cid": S["spouse"], "due_day": 41},
             {"state": "running", "kind": "inquire", "case_id": "c2",
              "officer_cid": Cc, "due_day": 9}], nm0, "x", "c1")
        check("D6 the officer and the due day come from the lord's own "
              "running order on the case",
              due == 41 and off and not deeds_api._officer_on(
                  [{"state": "done", "kind": "inquire", "case_id": "c1",
                    "officer_cid": Cc}], nm0, "x", "c1")[0])
        # a look-into he ordered himself, no case: looked 1; done: looked 2
        li = deeds.record(conn, "theft", Dd, victim_id=B, fort_id=fort,
                          county_id=county, minute=at(6), crime_key="theft",
                          deed_id="deed_book_lookinto")
        deeds.learn(conn, pid, li, "told", at(6), feel=False, queue=False)
        ms_ = [{"owner_pid": pid, "kind": "look_into", "deed_id": li,
                "state": "running"}]
        check("D7 his own look-into: 1 while it runs, 2 when it is over, 0 "
              "for a deed with none",
              deeds_api._looking(ms_, li) == 1
              and deeds_api._looking([dict(ms_[0], state="done")], li) == 2
              and deeds_api._looking(ms_, cov) == 0)

        # ---- A. a deed he does not know changes nothing ---------------------
        about_set = (A, B, Cc, Dd, E, S["G"], W1)
        snap = lambda: blob([deeds_api.window(conn, pid),
                             deeds_api.people(conn, pid),
                             [deeds_api.window(conn, pid, c) for c in about_set]])
        before = snap()
        unk = deeds.record(conn, "theft", A, victim_id=B, fort_id=fort,
                           county_id=county, minute=at(2), crime_key="theft",
                           deed_id="deed_book_unknown")
        je.mint_case(conn, "book_unknown", "theft", A, accuser_id=W1,
                     victim_id=B, fort_id=fort, county_id=county,
                     minted_minute=at(2), state="accused", deed_id=unk,
                     court="hall")
        unk2 = deeds.record(conn, "murder", Dd, victim_id=A, fort_id=fort,
                            county_id=county, minute=at(2), crime_key="murder",
                            deed_id="deed_book_unknown2")
        je.open_inquiry(conn, unk2, investigator_cid=W2, opened_by=W2,
                        minute=at(2))
        after = snap()
        check("A1 an unknown deed (one with a charge on it, one with an "
              "inquiry) changes no field of the window, the people or any "
              "soul's page", before == after)
        try:
            deeds_api.detail(conn, pid, unk)
            gone = False
        except deeds_api.NotFound:
            gone = True
        check("A2 ...and its sheet is NotFound", gone)

        # ---- C. a hidden doer raises no bar ---------------------------------
        for c in (Cc, E):
            nk.ensure_knows_name(conn, pid, c, "met", now_abs)
        p0 = deeds_api.people(conn, pid)
        c_before = blob(person(p0, Cc))
        hid = deeds.record(conn, "theft", Cc, victim_id=E, fort_id=fort,
                           county_id=county, minute=at(2), crime_key="theft",
                           deed_id="deed_book_hidden")
        deeds.learn(conn, pid, hid, "saw_unknown", at(2), feel=False,
                    queue=False)
        p1 = deeds_api.people(conn, pid)
        row_h = rows_of(deeds_api.window(conn, pid))[hid]
        check("C1 a deed seen done by a face he cannot name: no bar, no "
              "count, no weight under the real doer",
              blob(person(p1, Cc)) == c_before
              and hid not in [b["deed_id"] for x in p1["people"]
                              for b in x["bars"]], blob(person(p1, Cc)))
        check("C2 ...the row names no doer and the victim stands",
              justice_api._name_of(Cc) not in blob(row_h)
              and person(p1, E) is not None
              and person(p1, E)["deeds"] > person(p0, E)["deeds"])

        # ---- B. a tale and a true deed read alike ---------------------------
        X, Y, Z = W2, W1, S["H"]
        for c in (X, Y):
            nk.ensure_knows_name(conn, pid, c, "met", now_abs)
        pa = person(deeds_api.people(conn, pid), X) or {"weight": 0, "bars": []}
        true_id = deeds.record(conn, "theft", X, victim_id=Y, fort_id=fort,
                               county_id=county, minute=at(30),
                               crime_key="theft", deed_id="deed_book_true")
        deeds.learn(conn, pid, true_id, "told", at(30), feel=False,
                    queue=False, source=Z)
        pb = person(deeds_api.people(conn, pid), X)
        tale_id = rumours.mint(conn, "theft", [(X, "actor"), (Y, "victim")],
                               origin="invented", by=Z, minute=at(30),
                               fort_id=fort)
        deeds.learn(conn, pid, tale_id, "told", at(30), feel=False,
                    queue=False, source=Z)
        pc = person(deeds_api.people(conn, pid), X)
        rr = rows_of(deeds_api.window(conn, pid))
        strip = lambda r: {k: v for k, v in r.items()
                           if k not in ("id", "date", "year")}
        t_row, f_row = rr.get(tale_id), rr.get(true_id)
        check("B1 both are rows", bool(t_row and f_row))
        check("B2 a tale and a true deed of the same kind and cast give "
              "identical rows apart from ids and dates",
              t_row and f_row and strip(t_row) == strip(f_row),
              f"{strip(t_row or {})} / {strip(f_row or {})}")
        check("B3 ...they add the same weight and a bar of the same family "
              "and tier",
              pc["weight"] - pb["weight"] == pb["weight"] - pa["weight"] > 0
              and {(b["family"], b["tier"]) for b in pc["bars"]
                   if b["deed_id"] == tale_id}
              == {(b["family"], b["tier"]) for b in pc["bars"]
                  if b["deed_id"] == true_id} != set(), str((pa, pb, pc)))
        sx = deeds_api.detail(conn, pid, tale_id)
        sf = deeds_api.detail(conn, pid, true_id)
        keys = ("kind", "kind_label", "group", "text", "status",
                "status_label", "severity", "via", "belief", "standing",
                "case_id", "how_you_know", "can_cry")  # user's rule (WP-TRUTH): herald cries tales too
        check("B4 ...and their sheets agree on the new fields too",
              all(sx[k] == sf[k] for k in keys),
              str([(k, sx[k], sf[k]) for k in keys if sx[k] != sf[k]]))

        # ---- E. a disbelieved deed adds no weight ---------------------------
        base = person(deeds_api.people(conn, pid), X)["weight"]
        sev = rows_of(deeds_api.window(conn, pid))[true_id]["severity"]
        was = deeds_api._beliefs
        deeds_api._beliefs = lambda c, p, e: {d: ("disbelieved" if d == true_id
                                                  else "certain") for d in e}
        try:
            pe = person(deeds_api.people(conn, pid), X)
        finally:
            deeds_api._beliefs = was
        check("E1 a deed whose belief is disbelieved adds nothing to the "
              "weight (its bar may still stand)",
              pe["weight"] == base - sev and sev > 0
              and true_id in [b["deed_id"] for b in pe["bars"]],
              f"{base} {sev} {pe['weight']}")
        if deeds.has_word_cols(conn):
            conn.execute("MATCH (c:Character {id: $c})-[r:KNOWS_DEED]->"
                         "(d:Deed {id: $d}) SET r.belief = 'disbelieved'",
                         {"c": pid, "d": true_id})
            pd = person(deeds_api.people(conn, pid), X)
            check("E2 a deed he disbelieves in the graph adds no weight",
                  pd["weight"] == base - sev, f"{base} {sev} {pd['weight']}")
            conn.execute("MATCH (c:Character {id: $c})-[r:KNOWS_DEED]->"
                         "(d:Deed {id: $d}) SET r.belief = ''",
                         {"c": pid, "d": true_id})

        # ---- H. the people ---------------------------------------------------
        conn.execute("MATCH (c:Character {id: $c}) SET c.council_of = $p",
                     {"c": E, "p": pid})
        ppl = deeds_api.people(conn, pid)
        lst = ppl["people"]
        check("H1 the lord is row 0, group you, with a face",
              lst[0]["cid"] == pid and lst[0]["group"] == "you"
              and lst[0]["has_face"] is True and lst[0]["name"] == "You")
        check("H2 one row per soul, every field present",
              len({x["cid"] for x in lst}) == len(lst)
              and all({"cid", "name", "has_face", "group", "bars",
                       "bars_more", "weight", "in_hand", "deeds"} <= set(x)
                      and isinstance(x["has_face"], bool)
                      and not any("fresh" in x or "new" in x for x in [x])
                      for x in lst))
        sp = person(ppl, S["spouse"])
        check("H3 his wife (a victim he knows of) stands in his household; "
              "a councillor on his council; a soul beyond is beyond",
              sp is not None and sp["group"] == "household"
              and "council" in person(ppl, E)["groups"]
              and all(x["group"] in ("you", "household", "council", "beyond")
                      and x["group"] == x["groups"][0] for x in lst),
              str((sp, person(ppl, E))))
        g = person(ppl, S["G"])
        check("H4 a doer he is told of carries a bar (family, tier 3 for "
              "murder), the weight of it, and a case in hand",
              g is not None and g["weight"] >= 9 and g["in_hand"] is True
              and any(b["deed_id"] == S["d_murder_h"] and b["tier"] == 3
                      and b["family"] == "blood" for b in g["bars"]),   # the book's own family word
              str(g))
        check("H5 bars are gravest first and capped",
              all(len(x["bars"]) <= deeds_api.BARS_MAX for x in lst)
              and all([b["tier"] for b in x["bars"]]
                      == sorted((b["tier"] for b in x["bars"]), reverse=True)
                      for x in lst))
        check("H6 in_hand is the open case he knows: the soul whose deed he "
              "opened an inquiry on is in hand; one only a covert inquiry "
              "touches is not",
              person(ppl, Dd)["in_hand"] is True
              and person(ppl, Cc)["in_hand"] is False)
        check("H7 the route answers the same payload",
              blob(justice_api.get_deeds_people()) == blob(
                  deeds_api.people(conn, pid)))
        # the unmet soul: never named in the people
        named = nk.named_set(conn, pid) or set()
        fam = deeds_api.viewer_namer(conn, pid).family
        stranger = None
        for (cid, nm_) in _rows(
                conn, "MATCH (c:Character) WHERE coalesce(c.is_dead, false) = "
                      "false AND coalesce(c.is_placeholder, false) = false "
                      "AND NOT 'Player' IN c.roles "
                      "RETURN c.id, c.name ORDER BY c.id"):
            if cid not in named and cid not in fam and cid != pid and nm_ \
                    and not nm_.lower().startswith(("a ", "an ", "the ")):
                stranger = (cid, nm_)
                break
        if stranger:
            sid, sname = stranger
            st_ = deeds.record(conn, "theft", sid, victim_id=E, fort_id=fort,
                               county_id=county, minute=at(2),
                               crime_key="theft", deed_id="deed_book_stranger")
            deeds.learn(conn, pid, st_, "saw", at(2), feel=False, queue=False)
            ppl = deeds_api.people(conn, pid)
            check("H8 an unmet doer is no row and his true name is nowhere "
                  "in the people", person(ppl, sid) is None
                  and sname not in blob(ppl))
        else:
            check("H8 (no unmet soul in this world)", True)

        # ---- I. part ----------------------------------------------------------
        wg = deeds_api.window(conn, pid, S["G"])
        wh = deeds_api.window(conn, pid, S["H"])
        wd = deeds_api.window(conn, pid, S["D"])
        ww = deeds_api.window(conn, pid, W1)
        wp = deeds_api.window(conn, pid, pid)
        check("I1 about the doer: part did (seen) / said_of (heard); about the victim: suffered",
              rows_of(wd)[S["d_theft_e"]]["part"] == "did"
              and rows_of(wg)[S["d_murder_h"]]["part"] == "said_of"
              and rows_of(wh)[S["d_murder_h"]]["part"] == "suffered")
        check("I2 a witness of his own deed: part knows (yours_seen)",
              any(r["id"] == S["d_theft_by_lord"] and r["part"] == "knows"
                  for r in ww["yours_seen"]))
        check("I3 about himself: his own wrong is 'did'; no about= means "
              "no part",
              rows_of(wp)[S["d_theft_by_lord"]]["part"] == "did"
              and all("part" not in r for r in rows_of(
                  deeds_api.window(conn, pid)).values()))
        if deeds.has_word_cols(conn):
            conn.execute("MATCH (c:Character {id: $c})-[r:KNOWS_DEED]->"
                         "(d:Deed {id: $d}) SET r.belief = 'believed'",
                         {"c": pid, "d": S["d_murder_h"]})
            check("I4 marking a heard deed believed flips part from 'said_of' to 'did'",
                  rows_of(deeds_api.window(conn, pid, S["G"]))[
                      S["d_murder_h"]]["part"] == "did")
            conn.execute("MATCH (c:Character {id: $c})-[r:KNOWS_DEED]->"
                         "(d:Deed {id: $d}) SET r.belief = 'heard'",
                         {"c": pid, "d": S["d_murder_h"]})

        # ---- K. an old deed can still be pressed -------------------------------
        old = deeds.record(conn, "theft", S["B"], victim_id=E, fort_id=fort,
                           county_id=county, minute=at(700), crime_key="theft",
                           deed_id="deed_book_ancient")
        deeds.learn(conn, pid, old, "told", at(700), feel=False, queue=False)
        for i in range(305):
            x = deeds.record(conn, "cheating", S["H"], fort_id=fort,
                             county_id=county, minute=at(300 - i % 290),
                             crime_key="", deed_id=f"deed_book_pad_{i}")
            deeds.learn(conn, pid, x, "told", at(300 - i % 290), feel=False,
                        queue=False)
        sliced = [r["deed_id"] for r in
                  justice_api.accusable_deeds(conn, pid, [S["B"]])]
        direct = justice_api.accusable_deeds(conn, pid, [S["B"]], only_id=old)
        check("K1 premise: past the 300th known deed it drops out of the list",
              old not in sliced, str(len(sliced)))
        check("K2 with only_id it is still judged, pressable",
              [r["deed_id"] for r in direct] == [old] and direct[0]["pressable"])
        res = justice_api.accuse(conn, pid, S["B"], old)
        check("K3 accuse() presses it", bool(res.get("ok")), str(res))
        check("K4 only_id for a deed he does not hold judges nothing",
              justice_api.accusable_deeds(conn, pid, [A], only_id=unk) == [])

        # ---- V / R / K (Package B): via, public_record, chancellor label ----
        for c in (A, Dd):
            nk.ensure_knows_name(conn, pid, c, "met", now_abs)
        tell_all = justice_api.tellable_deeds(conn, pid)
        tell_talk = justice_api.tellable_deeds(conn, pid, [S["B"]])
        conf_rows = justice_api.confrontable_deeds(conn, pid, [A, Dd, S["H"]])
        check("V1 every row of tellable_deeds and confrontable_deeds carries "
              "the lord's own edge via",
              bool(tell_all) and bool(tell_talk) and bool(conf_rows)
              and all(r.get("via") and r["via"] == deeds.via_of(
                  conn, pid, r["deed_id"])
                  for lst in (tell_all, tell_talk, conf_rows) for r in lst),
              str((tell_all[:2], conf_rows[:2])))

        from db import town_court as tc
        room_info = ms.moot_room(conn, fort)
        hall_room = (room_info[0] if room_info else "") or fort
        d_r1 = deeds.record(conn, "theft", A, victim_id=E, fort_id=fort,
                            county_id=county, minute=at(1), crime_key="theft",
                            deed_id="deed_book_r1_guilty")
        deeds.learn(conn, pid, d_r1, "saw", at(1), feel=False, queue=False)
        k_r1 = je.mint_case(conn, "book_r1_guilty", "theft", A, accuser_id=E,
                            victim_id=E, fort_id=fort, county_id=county,
                            minted_minute=at(1), state="settled",
                            deed_id=d_r1, court="hall")
        tc.witness_judgement(conn, f"ev_moot_{fort}_r1",
                             je.case_of(conn, k_r1), "bot", pid, now_abs,
                             {pid: hall_room, A: hall_room}, hall_room)
        pr1 = deeds_api.public_record(conn, pid, A)
        check("R1 a judgement deed minted through witness_judgement with the "
              "lord in the hall gives public_record one line",
              len(pr1) == 1
              and set(pr1[0]) == {"deed_id", "line", "minute"}
              and pr1[0]["minute"] == int(now_abs)
              and pr1[0]["line"].startswith(("Doomed for ", "Cleared of ")),
              str(pr1))

        d_r2_tale = rumours.mint(conn, "theft",
                                 [(W1, "actor"), (E, "victim")],
                                 origin="invented", by=W2, minute=at(1),
                                 fort_id=fort)
        k_r2 = je.mint_case(conn, "book_r2_innocent", "theft", W1,
                            accuser_id=W2, victim_id=E, fort_id=fort,
                            county_id=county, minted_minute=at(1),
                            state="settled", deed_id=d_r2_tale, court="hall")
        tc.witness_judgement(conn, f"ev_moot_{fort}_r2",
                             je.case_of(conn, k_r2), "bot", pid, now_abs,
                             {pid: hall_room, W1: hall_room}, hall_room)
        d_r2b_tale = rumours.mint(conn, "assault",
                                  [(W2, "actor"), (E, "victim")],
                                  origin="invented", by=W1, minute=at(1),
                                  fort_id=fort)
        k_r2b = je.mint_case(conn, "book_r2b_innocent", "assault", W2,
                             accuser_id=W1, victim_id=E, fort_id=fort,
                             county_id=county, minted_minute=at(1),
                             state="settled", deed_id=d_r2b_tale, court="hall")
        tc.witness_judgement(conn, f"ev_moot_{fort}_r2b",
                             je.case_of(conn, k_r2b), "stocks", pid, now_abs,
                             {pid: hall_room, W2: hall_room}, hall_room)
        pr2 = deeds_api.public_record(conn, pid, W1)
        pr2b = deeds_api.public_record(conn, pid, W2)
        check("R2 an innocent soul doomed gives a line of the same shape "
              "(identical on same crime/doom/year; nothing depends on guilt)",
              len(pr2) == 1 and len(pr2b) == 1
              and pr2[0]["line"] == pr1[0]["line"]
              and pr2b[0]["line"] == pr1[0]["line"].replace(
                  "theft", "assault").replace(": bot to the wronged.", ": a day in the stocks."),
              str((pr1, pr2, pr2b)))

        k_r3 = je.mint_case(conn, "book_r3_unheld", "theft", Cc, accuser_id=E,
                            victim_id=E, fort_id=fort, county_id=county,
                            minted_minute=at(1), state="settled", court="hall")
        tc.witness_judgement(conn, f"ev_moot_{fort}_r3",
                             je.case_of(conn, k_r3), "bot", E, now_abs,
                             {E: hall_room, Cc: hall_room}, hall_room)
        check("R3 a soul with no judgement the lord holds gives []",
              deeds_api.public_record(conn, pid, S["spouse"]) == []
              and deeds_api.public_record(conn, pid, Cc) == [])

        c_chan = je.mint_case(conn, "book_chan_took", "theft", Dd,
                              accuser_id=W1, victim_id=W2, fort_id=fort,
                              county_id=county, minted_minute=at(1),
                              state="accused", court="hall",
                              detail={"chancellor_took": int(now_abs),
                                      "chancellor_cid": E})
        roll = justice_api.get_cases()
        docket_by_id = {r["id"]: r for r in (roll["heard"] + roll["read"])}
        r_chan = docket_by_id.get(c_chan)
        r_plain = docket_by_id.get(S["case_theft_lord"])
        check("K1 a hall case with chancellor_took carries chancellor: True "
              "in heard/read; one without it carries no chancellor key",
              bool(r_chan and r_plain)
              and r_chan.get("chancellor") is True
              and r_chan.get("chancellor_name") == justice_api._name_of(E)
              and "chancellor" not in r_plain
              and "chancellor_name" not in r_plain,
              str((r_chan, r_plain)))

        # ---- W (Package W): who line on the People list ----------------------
        ppl_w = deeds_api.people(conn, pid)["people"]
        check("W1 every row of people() has a string who; the lord's own row has ''",
              bool(ppl_w)
              and all("who" in x and isinstance(x["who"], str) for x in ppl_w)
              and ppl_w[0]["cid"] == pid and ppl_w[0]["who"] == "",
              str([(x["cid"], x.get("who")) for x in ppl_w[:5]]))

        _REP_WORDS = ("talked of", "of ill repute", "notorious")
        bad_w2 = []
        for x in ppl_w:
            w_s = x["who"]
            got_r = (w_s.rsplit(" · ", 1)[1] if " · " in w_s
                     else (w_s if w_s in _REP_WORDS else ""))
            want_r = "" if x["cid"] == pid else deeds.infamy_word_of(conn, pid, x["cid"])
            if got_r != want_r or (not want_r and any(rw in w_s for rw in _REP_WORDS)):
                bad_w2.append((x["cid"], w_s, got_r, want_r))
        check("W2 every row's repute part equals deeds.infamy_word_of (and '' carries no repute word)",
              not bad_w2, str(bad_w2[:5]))

        ppl_by_id = {x["cid"]: x for x in ppl_w}
        fam_pick = next(
            ((bkt, fc) for bkt, lst in player_api._family_of(pid).items()
             for fc, _fn in lst if fc in ppl_by_id), None)
        if fam_pick:
            fbkt, fcid = fam_pick
            fg = (_rows(conn, "MATCH (c:Character {id: $c}) RETURN c.gender", {"c": fcid}) or [[""]])[0][0] or ""
            want_tie = deeds_api._tie_words(fbkt, fg)
            check("W3 a soul of the lord's family carries the matching tie words",
                  bool(want_tie) and want_tie in ppl_by_id[fcid]["who"],
                  f"{fbkt} {fcid} want={want_tie!r} got={ppl_by_id[fcid]['who']!r}")
        else:
            check("W3 (no family soul in the people list to check)", True)

        from db import bulk_reads as _br, lieges as _lg
        all_cands = _rows(
            conn, "MATCH (c:Character) WHERE coalesce(c.is_dead, false) = false "
                  "AND coalesce(c.is_placeholder, false) = false "
                  "AND NOT 'Player' IN c.roles "
                  "RETURN c.id, c.name, c.roles, c.gender, coalesce(c.council_of, '') "
                  "ORDER BY c.id")
        met_w = _br.met_set(conn, pid, [r[0] for r in all_cands])
        house_w = deeds_api._household(conn, pid, deeds_api.viewer_namer(conn, pid))
        tiers_w = _lg.top_tiers_of(conn, [r[0] for r in all_cands])
        far_cid, far_station = None, ""
        for cid_, nm_, rls_, gen_, co_ in all_cands:
            if (cid_ == pid or cid_ in met_w or cid_ in house_w or co_ == pid
                    or not nm_ or nm_.lower().startswith(("a ", "an ", "the "))):
                continue
            st_w = deeds_api._station_word(rls_, tiers_w.get(cid_), gen_)
            if far_cid is None or (st_w and not far_station):
                far_cid, far_station = cid_, st_w
            if far_station:
                break
        if far_cid:
            nk.ensure_knows_name(conn, pid, far_cid, "spoken", now_abs)
            d_far = deeds.record(conn, "theft", A, victim_id=far_cid, fort_id=fort,
                                 county_id=county, minute=at(1), crime_key="theft",
                                 deed_id="deed_book_w4_far")
            deeds.learn(conn, pid, d_far, "told", at(1), feel=False, queue=False)
            ppl_w4 = deeds_api.people(conn, pid)
            far_row = person(ppl_w4, far_cid)
            far_rep = deeds.infamy_word_of(conn, pid, far_cid)
            check("W4 an unmet non-family/household/council soul carries no station",
                  far_row is not None and far_row["who"] == far_rep
                  and (not far_station or far_station not in far_row["who"].lower()),
                  f"{far_cid} station={far_station!r} row={far_row}")
        else:
            ppl_w4 = deeds_api.people(conn, pid)
            check("W4 (no unmet outside soul in this world)", True)

        bad_w5 = [(x["cid"], x["who"]) for x in ppl_w4["people"]
                  if "shadow" in x["who"].lower() or "contact" in x["who"].lower()]
        check("W5 no who contains 'shadow' or 'contact' (case-insensitive)",
              not bad_w5
              and deeds_api._station_word(["Resident", "Shadow", "Contact"], None, "Male") == ""
              and deeds_api._station_word(["Resident", "Shadow", "Knight"], None, "Male") == "knight",
              str(bad_w5[:5]))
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
