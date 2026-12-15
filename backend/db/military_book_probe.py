"""
military_book_probe.py - the Military book's backend payload and acts
(backend/military_api.py).

Runs offline on a COPY of the world (no server, no model):
    backend/.venv/Scripts/python.exe backend/db/run_probes.py --probe military_book_probe

  A  build_book: every top-level key and the per-section shapes, with types
  B  set_target changes the target; refresh_caps leaves no title above its cap
  C  put_to_council queues a press_claim / press_independence proposal
  D  appoint_governor is refused for the primary seat
  E  a bad act is a refused envelope, never an exception
"""
import os
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.dirname(HERE))

if not os.environ.get("SOVEREIGN_WORLD_DIR"):
    print("REFUSING to run: SOVEREIGN_WORLD_DIR unset - use run_probes.py "
          "(the live world must never be opened by a probe).")
    sys.exit(2)
os.environ.setdefault("SOVEREIGN_NO_LLM", "1")

import kuzu  # noqa: E402
from db import world_paths  # noqa: E402

PASS = 0
FAIL = 0


def check(label, ok, detail=""):
    global PASS, FAIL
    if ok:
        PASS += 1
        print(f"  ok    {label}")
    else:
        FAIL += 1
        print(f"  FAIL  {label}  {detail}")


def rows(conn, q, p=None):
    res = conn.execute(q, p or {})
    out = []
    while res.has_next():
        out.append(res.get_next())
    return out


def run(conn):
    from db import finance_engine as fe, manpower, titles, war_engine as we
    import military_api as ma
    import war_api
    fe.ensure_schema(conn)
    we.configure(conn)
    war_api.configure(conn)
    ma.configure(conn)

    pid, top, kind = we._player_war_title(conn)
    if not pid or not top:
        check("fixtures (skipped: no player title)", True)
        return
    tids = we._player_and_titles(conn)[1]

    # ------------------------------------------------------------- A
    print("A. the payload")
    book = ma.build_book(conn)
    check("top-level keys",
          all(k in book for k in ("lord", "muster", "claims", "wars", "realm"))
          and isinstance(book["wars"], dict)
          and all(k in book["wars"] for k in ("wars", "truces", "prisoners", "church",
                                              "mercy", "your_part", "my_wars",
                                              "captive")), str(list(book)))
    lord = book["lord"]
    check("lord shape", lord["cid"] == pid and isinstance(lord["name"], str)
          and lord["kind"] in ("top", "vassal") and lord["war_title"] == top
          and isinstance(lord["independent"], bool)
          and isinstance(lord["titles"], list) and lord["titles"], str(lord)[:200])
    check("every held title is listed with the keys",
          {t["id"] for t in lord["titles"]} == set(tids)
          and all({"id", "name", "tier", "primary", "county_id", "governor"} <= set(t)
                  for t in lord["titles"]))
    check("exactly one primary seat", sum(1 for t in lord["titles"] if t["primary"]) == 1)
    check("liege is None or has its keys",
          lord["liege"] is None or {"title_id", "name", "ruler_name"} <= set(lord["liege"]))
    mu = book["muster"]
    check("muster keys", all(k in mu for k in ("counties", "retinue", "companies",
                                               "company_kinds", "hire_options",
                                               "slots_free")))
    check("company kinds are the table", {k["kind"] for k in mu["company_kinds"]}
          >= {"spears", "bows", "horse"}
          and all({"kind", "label", "size", "wage", "needs_work"} <= set(k)
                  for k in mu["company_kinds"]))
    check("slots_free is an int, hire_options a list",
          isinstance(mu["slots_free"], int) and isinstance(mu["hire_options"], list))
    check("retinue passes the finance view through",
          isinstance(mu["retinue"], dict) and "retinue" in mu["retinue"])
    for c in mu["counties"]:
        ok = {"county_id", "title_id", "name", "people", "adders", "works_built"} <= set(c) \
            and "levy_pool" in c["people"] and "company_slots" in c["adders"] \
            and isinstance(c["works_built"], list)
        check(f"county {c['name']} shape", ok, str(c)[:200])
    cl = book["claims"]
    check("claims keys", all(k in cl for k in ("held", "missions", "eligible",
                                               "officers", "causes", "win")))
    check("eligible has the three mission kinds",
          set(cl["eligible"]) == {"fabricate_claim", "forge_pretext", "sanctify_cause"})
    check("officers has the four offices",
          set(cl["officers"]) == {"chancellor", "spymaster", "chaplain", "marshal"})
    check("causes is the council block",
          isinstance(cl["causes"], dict) and "causes" in cl["causes"]
          and isinstance(cl["causes"]["causes"], list))
    for c in cl["causes"]["causes"]:
        check("each cause carries heard and terms",
              {"cb", "def_top", "line", "counsel", "private", "heard", "terms"} <= set(c))
    check("win line is a sentence", cl["win"].endswith("seat falls."))
    re_ = book["realm"]
    check("realm keys", all(k in re_ for k in ("duchies", "kingdoms", "empire",
                                               "independence_cause",
                                               "governor_candidates", "charter")))
    check("empire block", set(re_["empire"]) == {"eligible", "held_kingdoms", "exists"}
          and isinstance(re_["empire"]["eligible"], bool))
    for d in re_["duchies"] + re_["kingdoms"]:
        check("realm row shape", {"title_id", "name", "holder_name", "held", "total",
                                  "claimed", "mine"} <= set(d))
    for g in re_["governor_candidates"]:
        check("candidate shape", {"cid", "name", "kin", "age"} <= set(g)
              and g["age"] >= 16)
    check("charter is None or has its keys",
          re_["charter"] is None
          or {"duchy_tid", "gift", "eligible"} <= set(re_["charter"]))
    check("wars lists are lists", isinstance(book["wars"]["wars"], list)
          and isinstance(book["wars"]["truces"], list))

    # ------------------------------------------------------------- B
    print("B. set_target + refresh_caps")
    seat_tid, county = titles.primary_seat(conn, pid)
    if county:
        mst = manpower.load_state(conn)
        before = manpower.ensure_people(conn, mst, county)["target"]["arms"]
        want = 30.0 if abs(before - 30.0) > 1 else 40.0
        r = ma.do_act(conn, ma.MilitaryActBody(action="set_target", county_id=county,
                                               pool="arms", pct=want))
        check("set_target accepted", r["ok"], str(r))
        after = manpower.load_state(conn)["counties"][county]["target"]["arms"]
        check("the arms target moved", abs(after - want) < 1.0 and abs(after - before) > 0.5,
              f"{before} -> {after}")
        caps = we._load_state(conn).get("mil_cap") or {}
        strength = {r_[0]: int(r_[1]) for r_ in rows(
            conn, "MATCH (t:TitleNode) RETURN t.id, coalesce(t.military_strength, 0)")}
        over = [t for t, v in strength.items() if t in caps and v > caps[t]]
        check("no title stands above its cap", not over, str(over[:3]))
        bad = ma.do_act(conn, ma.MilitaryActBody(action="set_target", county_id=county,
                                                 pool="nonsense", pct=10))
        check("an unknown pool is refused", not bad["ok"])
        other = ma.do_act(conn, ma.MilitaryActBody(action="set_target",
                                                   county_id="loc_nowhere",
                                                   pool="arms", pct=10))
        check("a county not his is refused", not other["ok"])

    # ------------------------------------------------------------- C
    print("C. put_to_council")
    rival = rows(conn, "MATCH (t:TitleNode) WHERE t.id <> $t AND t.tier IN "
                       "['Duke','King'] RETURN t.id ORDER BY t.id", {"t": top})
    rival = rival[0][0] if rival else None
    if rival:
        r = ma.do_act(conn, ma.MilitaryActBody(action="put_to_council", cb="cb_claim",
                                               def_top=rival))
        # the matters agenda replaced the single proposal slot (one store)
        from db import matters as _mt
        # (the agenda has ONE title: the council's, not necessarily the war title)
        ctitle = _mt.council_title_id(conn, pid) or top
        q = next((a for a in _mt.agenda(conn, ctitle) if a["kind"] == "press_claim"), None)
        check("a claim is queued as press_claim",
              r["ok"] and q and q["kind"] == "press_claim"
              and q["args"]["cb"] == "cb_claim" and q["args"]["def_top"] == rival
              and q["args"].get("def_name"), f"{r} {q}")
        r = ma.do_act(conn, ma.MilitaryActBody(action="put_to_council",
                                               cb="cb_independence", def_top=rival))
        q = next((a for a in _mt.agenda(conn, ctitle) if a["kind"] == "press_independence"), None)
        check("independence is queued as press_independence",
              r["ok"] and q and q["kind"] == "press_independence", f"{r} {q}")

    # ------------------------------------------------------------- D
    print("D. appoint_governor")
    anyone = rows(conn, "MATCH (c:Character) WHERE c.id <> $p AND "
                        "coalesce(c.is_dead, false) = false RETURN c.id ORDER BY c.id "
                        "LIMIT 1", {"p": pid})[0][0]
    r = ma.do_act(conn, ma.MilitaryActBody(action="appoint_governor", tid=seat_tid,
                                           cid=anyone))
    check("the primary seat takes no governor", not r["ok"] and r["reason"]
          in ("primary_seat", "not_county"), str(r))
    check("and no GOVERNS edge was written", titles.governor_of(conn, seat_tid) is None)

    # ------------------------------------------------------------- E
    print("E. refusals are envelopes")
    for body in (ma.MilitaryActBody(action="nonsense"),
                 ma.MilitaryActBody(action="start_mission", kind="nope"),
                 ma.MilitaryActBody(action="cancel_mission", mission_id="mis_x"),
                 ma.MilitaryActBody(action="recall_governor", tid=seat_tid),
                 ma.MilitaryActBody(action="proclaim_empire"),
                 ma.MilitaryActBody(action="petition_charter", duchy_tid="title_nowhere")):
        try:
            r = ma.military_act(body)
            check(f"{body.action} -> ok False with a reason",
                  r["ok"] is False and isinstance(r["reason"], str) and r["reason"]
                  and isinstance(r["lines"], list), str(r))
        except Exception as exc:
            check(f"{body.action} did not raise", False, str(exc))


def main():
    print("=== military book probe ===")
    db = kuzu.Database(world_paths.db_file())
    conn = kuzu.Connection(db)
    try:
        run(conn)
    finally:
        del conn
        db.close()
    print(f"\n=== {PASS} passed, {FAIL} failed ===")
    sys.exit(0 if FAIL == 0 else 1)


if __name__ == "__main__":
    main()
