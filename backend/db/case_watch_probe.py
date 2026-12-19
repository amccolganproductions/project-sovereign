"""
case_watch_probe.py - cases C6b: the spymaster WATCHES a soul and READS HIS LETTERS
(officer_missions.start_watch / start_read_letters / watch_tick / read_letters_hook,
post_engine.copy_letter_for). Synthetic fixtures; runs on a COPY of any world:
    backend\\.venv\\Scripts\\python.exe backend\\db\\run_probes.py --probe case_watch_probe

  A. start_watch refuses: no spymaster, the lord himself, the spymaster himself, a dead soul, a
     second watch while one runs
  B. watch_tick with no active watch makes ZERO queries; a watch's room changes are recorded
     (only on a change) and the log is capped at 16
  C. the due report: DYN_FIND_WATCH names the places and the top companions (lord's tokens), the
     finding `watch` {c: companions, r: places, t: watched} lands on the case; alone -> the ALONE line
  D. the notice roll is stable for a mission and honours the traits
  E. a letter to a watched soul gives the lord a readable copy (once), the count reaches the
     `letters` finding and the report; zero letters still reports
"""
import json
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
from db import probe_fixtures  # noqa: E402
from db import world_paths  # noqa: E402
from db import finance_engine as fe  # noqa: E402
from db import deeds, justice_engine as je  # noqa: E402
from db import officer_missions as om, word, post_engine as pe  # noqa: E402

PASS = 0
FAIL = 0
SENT = []


def check(label, ok, detail=""):
    global PASS, FAIL
    if ok:
        PASS += 1
        print(f"  ok    {label}")
    else:
        FAIL += 1
        print(f"  FAIL  {label}  {detail}")


def char(conn, cid, roles=(), council_of="", traits=(), intrigue=10, dead=False):
    probe_fixtures.create_cypher(conn,
        "CREATE (c:Character {id: $id, name: $id, gold: 0, roles: $r, council_of: $co, "
        "visible_traits: $t, hidden_traits: [], stewardship: 10, intrigue: $i, "
        "is_noble: false, is_dead: $d})",
        {"id": cid, "r": list(roles), "co": council_of, "t": list(traits), "i": intrigue, "d": dead})


def room(conn, rid, name):
    probe_fixtures.create_cypher(conn, "CREATE (l:LocationNode {id: $i, name: $n, type: 'room'})",
                                 {"i": rid, "n": name})


def move(conn, cid, rid):
    conn.execute("MATCH (c:Character {id: $c})-[r:LOCATED_IN]->(:LocationNode) DELETE r", {"c": cid})
    conn.execute("MATCH (c:Character {id: $c}), (l:LocationNode {id: $l}) CREATE (c)-[:LOCATED_IN]->(l)",
                 {"c": cid, "l": rid})


def fake_send(conn, **kw):
    SENT.append(kw)
    return "ev"


class Counting:
    """Wraps a connection and counts execute calls."""
    def __init__(self, conn):
        self._c, self.n = conn, 0

    def execute(self, *a, **k):
        self.n += 1
        return self._c.execute(*a, **k)

    def __getattr__(self, name):
        return getattr(self._c, name)


def run_all(conn):
    import dialogue_dynamic_ext as ddx
    fe.ensure_schema(conn)
    deeds.configure(conn)
    deeds.ensure_schema(conn)
    je.configure(conn)
    today = om._today(conn)
    state = {"missions": [], "tidings": []}
    char(conn, "cw_lord")
    char(conn, "cw_off", ("Spymaster",), "cw_lord", intrigue=12)
    char(conn, "cw_reeve", ("Reeve",), "cw_lord")
    char(conn, "cw_miller")
    char(conn, "cw_smith")
    char(conn, "cw_dead", dead=True)
    for rid, nm in (("cw_hall", "the hall"), ("cw_mill", "the mill-house"), ("cw_yard", "the yard")):
        room(conn, rid, nm)
    move(conn, "cw_reeve", "cw_hall")
    move(conn, "cw_miller", "cw_mill")
    move(conn, "cw_smith", "cw_yard")
    deeds_id = deeds.record(conn, "embezzlement", "cw_reeve", victim_id="cw_lord", minute=399000,
                            origin="probe", ref_id="treasury_cw", facts=["pence:500"], deed_id="deed_cw")
    case = je.open_inquiry(conn, deeds_id, opened_by="cw_lord")["case_id"]

    print("\nA. refusals")
    r = om.start_watch(conn, "cw_lord", "cw_lord", day_ord=today, state=state)
    check("the lord cannot be the one watched", not r["ok"], str(r))
    r = om.start_watch(conn, "cw_lord", "cw_off", day_ord=today, state=state)
    check("nor the spymaster himself", not r["ok"], str(r))
    r = om.start_watch(conn, "cw_lord", "cw_dead", day_ord=today, state=state)
    check("nor the dead", not r["ok"], str(r))
    r = om.start_watch(conn, "cw_miller_nobody_lord", "cw_reeve", day_ord=today, state=state)
    check("no spymaster seat filled -> refused", not r["ok"], str(r))
    r = om.start_watch(conn, "cw_lord", "cw_reeve", case_id=case, day_ord=today, state=state)
    check("a watch starts", r["ok"] and r.get("due_day") == today + 3, str(r))
    r2 = om.start_watch(conn, "cw_lord", "cw_miller", day_ord=today, state=state)
    check("a second watch is refused", not r2["ok"], str(r2))
    mid = r.get("mission_id")

    print("\nB. the hourly tick")
    om._HINT.update(conn=0, w=None, l=None, at=-999, hour=-1)
    quiet = {"missions": []}
    fe._save_state(conn, quiet)
    cc = Counting(conn)
    om.watch_tick(cc, (today * 1440) + 600)
    n_first = cc.n
    cc.n = 0
    om.watch_tick(cc, (today * 1440) + 660)
    check("no watch afoot -> the next hour makes ZERO queries", cc.n == 0, f"{cc.n} (first {n_first})")
    fe._save_state(conn, state)
    om._HINT["w"] = om._HINT["l"] = None
    base = today * 1440 + 700
    for i, rid in enumerate(["cw_hall", "cw_hall", "cw_mill", "cw_miller_gone"]):
        if rid == "cw_miller_gone":
            continue
        move(conn, "cw_reeve", rid)
        om.watch_tick(conn, base + 60 * i)
    st = fe._load_state(conn)
    m = [x for x in st["missions"] if x.get("id") == mid][0]
    names = [e["n"] for e in m["log"]]
    check("the room changes are recorded, a repeat is not", names == ["the hall", "the mill-house"], str(names))
    check("the miller is a companion in the mill-house", m["log"][-1]["w"] == ["cw_miller"], str(m["log"]))
    for i in range(30):
        move(conn, "cw_reeve", "cw_yard" if i % 2 else "cw_hall")
        om.watch_tick(conn, base + 60 * (10 + i))
    st = fe._load_state(conn)
    m = [x for x in st["missions"] if x.get("id") == mid][0]
    check("the log is capped at 16", len(m["log"]) == 16, str(len(m["log"])))
    m["log"] = [{"d": today, "r": "cw_hall", "n": "the hall", "w": []},
                {"d": today, "r": "cw_mill", "n": "the mill-house", "w": ["cw_miller"]},
                {"d": today, "r": "cw_hall", "n": "the hall", "w": []},
                {"d": today, "r": "cw_mill", "n": "the mill-house", "w": ["cw_miller", "cw_smith"]}]

    print("\nC. the due report")
    del SENT[:]
    real_send = word.send_word
    word.send_word = fake_send
    try:
        for d in range(today, today + 4):
            om.daily_step(conn, st, d)
    finally:
        word.send_word = real_send
    check("the watch is done", m.get("state") == "done", str(m.get("state")))
    facts = " | ".join((SENT[0] if SENT else {}).get("facts") or [])
    want = ddx.fill(ddx.DYN_FIND_WATCH, watched=word.tok("cw_reeve"), days="these three days",
                    places="the hall and the mill-house",
                    **{"with": word.tok("cw_miller") + " and " + word.tok("cw_smith")})
    check("the report is DYN_FIND_WATCH with places and companions", want in facts, facts)
    check("its bearer is the officer", (SENT[0] if SENT else {}).get("bearer") == "cw_off")
    found = (je.case_of(conn, case).get("detail_obj") or {}).get("found") or []
    f = [x for x in found if x.get("k") == "watch"]
    check("the finding watch {c, r, t, by}", f and f[0]["c"][0] == "cw_miller" and "mill-house" in f[0]["r"]
          and f[0]["t"] == "cw_reeve" and f[0]["by"] == "cw_off", str(found))
    import cases_api
    nm = cases_api._finding_named(f[0], lambda c: c)
    check("_finding_named carries watched / places / with", nm.get("watched") == "cw_reeve"
          and "mill-house" in nm.get("places", "") and "cw_miller" in nm.get("with", ""), str(nm))

    print("\nD. the notice roll")
    p = om.notice_p(conn, "cw_off", "cw_reeve")
    check("p in 0.05..0.5", 0.05 <= p <= 0.5, str(p))
    char(conn, "cw_sly", traits=("Deceitful", "Paranoid"))
    check("a Deceitful, Paranoid soul is likelier to notice", om.notice_p(conn, "cw_off", "cw_sly") > p + 0.15)
    fake = {"id": "mis_x", "watched": "cw_reeve", "officer_cid": "cw_off"}
    a = om.h01(f"watchnotice|{fake['id']}|{fake['watched']}")
    check("the keyed die is stable", a == om.h01(f"watchnotice|{fake['id']}|{fake['watched']}"))

    print("\nE. letters read")
    st = {"missions": [], "tidings": []}
    fe._save_state(conn, st)
    r = om.start_read_letters(conn, "cw_lord", "cw_miller", case_id=case, day_ord=today + 10, state=st)
    check("read_letters starts", r["ok"], str(r))
    fe._save_state(conn, st)
    om._HINT["w"] = om._HINT["l"] = None
    lid = pe.create_letter(conn, "cw_smith", "cw_miller", "Meet me at the mill after dark.",
                           origin="instrument")
    letter = pe.load_letter(conn, lid)
    pe.save_letter(conn, dict(letter, origin="npc"))
    letter = pe.load_letter(conn, lid)
    check("a letter to the watched soul is copied", om.read_letters_hook(conn, letter, today * 1440 + 100))
    own = conn.execute("MATCH (c:Character {id: 'cw_lord'})-[:OWNS_ITEM]->(i:ItemNode) "
                       "WHERE i.id STARTS WITH 'ltr_' RETURN i.blob ORDER BY i.id")
    bodies = []
    while own.has_next():
        bodies.append(json.loads(own.get_next()[0]).get("body"))
    check("the lord holds a readable copy of the body", "Meet me at the mill after dark." in bodies, str(bodies))
    check("a letter is copied once", not om.read_letters_hook(conn, pe.load_letter(conn, lid), today * 1440 + 101))
    st = fe._load_state(conn)
    check("the count reaches the mission", st["missions"][-1].get("n") == 1, str(st["missions"][-1]))
    del SENT[:]
    word.send_word = fake_send
    try:
        for d in range(today + 10, today + 16):
            om.daily_step(conn, st, d)
    finally:
        word.send_word = real_send
    found = (je.case_of(conn, case).get("detail_obj") or {}).get("found") or []
    fl = [x for x in found if x.get("k") == "letters"]
    check("the finding letters {c:[watched], r: n}", fl and fl[0]["c"] == ["cw_miller"] and fl[0]["r"] == "1", str(found))
    facts = " | ".join((SENT[0] if SENT else {}).get("facts") or [])
    check("the report is DYN_FIND_LETTERS_ONE for a single letter",
          ddx.fill(ddx.DYN_FIND_LETTERS_ONE, watched=word.tok("cw_miller")) in facts, facts)
    st = {"missions": [], "tidings": []}
    r = om.start_read_letters(conn, "cw_lord", "cw_smith", day_ord=today + 20, state=st)
    del SENT[:]
    word.send_word = fake_send
    try:
        for d in range(today + 20, today + 26):
            om.daily_step(conn, st, d)
    finally:
        word.send_word = real_send
    check("zero letters still reports (DYN_FIND_LETTERS_NONE)", bool(SENT) and ddx.fill(ddx.DYN_FIND_LETTERS_NONE,
          watched=word.tok("cw_smith")) in " | ".join(SENT[0].get("facts") or []), str(SENT))
    st = {"missions": [], "tidings": []}
    om.start_read_letters(conn, "cw_lord", "cw_smith", day_ord=today + 30, state=st)
    m2 = st["missions"][-1]
    m2["n"] = 2
    del SENT[:]
    word.send_word = fake_send
    try:
        for d in range(today + 30, today + 36):
            om.daily_step(conn, st, d)
    finally:
        word.send_word = real_send
    check("two letters report DYN_FIND_LETTERS with the count", bool(SENT) and ddx.fill(ddx.DYN_FIND_LETTERS,
          n="two", watched=word.tok("cw_smith")) in " | ".join(SENT[0].get("facts") or []), str(SENT))
    print("\nF. a mission ends when its spymaster does")
    st = {"missions": [], "tidings": []}
    om.start_watch(conn, "cw_lord", "cw_smith", day_ord=today + 40, state=st)
    conn.execute("MATCH (c:Character {id: 'cw_off'}) SET c.is_dead = true")
    out = om.daily_step(conn, st, today + 41)       # BEFORE the due day: the watch is cancelled at once
    check("the spymaster's death cancels the watch before its due day and a tiding says so",
          st["missions"][-1].get("state") == "cancelled" and bool(out["tidings"]), str(st["missions"][-1]))

    print("\nG. _suspects() includes watched target & narrative watch sightings (zero-leak)")
    conn.execute("MATCH (c:Character {id: 'cw_off'}) SET c.is_dead = false")
    import cases_api as _ca
    namer = deeds.viewer_namer(conn, "cw_lord")
    cobj = je.case_of(conn, case)
    susp_both = _ca._suspects(conn, "cw_lord", cobj, f, namer, False, [])
    check("_suspects includes watched target (cw_reeve) alongside companions",
          "cw_reeve" in [s["cid"] for s in susp_both] and "cw_miller" in [s["cid"] for s in susp_both]
          and "cw_lord" not in [s["cid"] for s in susp_both], str(susp_both))
    f_alone = [{"k": "watch", "c": [], "r": "the hall", "by": "cw_off", "d": today + 3, "t": "cw_reeve"}]
    susp_alone = _ca._suspects(conn, "cw_lord", cobj, f_alone, namer, False, [])
    check("_suspects includes watched target even when watch saw no companions",
          [s["cid"] for s in susp_alone] == ["cw_reeve"], str(susp_alone))
    # Zero-leak check: unknown-doer deed with watch on innocent bystander never leaks true doer
    did_u = deeds.record(conn, "theft", "cw_reeve", victim_id="cw_lord", minute=399050,
                         origin="probe", ref_id="cw_unk", deed_id="deed_cw_unk")
    deeds.learn(conn, "cw_lord", did_u, "told_unknown", 399060, feel=False, queue=False)
    case_u = je.open_inquiry(conn, did_u, opened_by="cw_lord")["case_id"]
    f_byst = [{"k": "watch", "c": ["cw_smith"], "r": "the yard", "by": "cw_off", "d": today + 4, "t": "cw_miller"}]
    susp_u = _ca._suspects(conn, "cw_lord", je.case_of(conn, case_u), f_byst, namer, False, [])
    check("zero-leak: watch on innocent bystander never leaks hidden doer on *_unknown deed",
          set(s["cid"] for s in susp_u) == {"cw_miller", "cw_smith"} and "cw_reeve" not in [s["cid"] for s in susp_u],
          str(susp_u))
    # Narrative watch sightings: after-dark movement + repeated private meeting
    stN = {"missions": [], "tidings": []}
    om.start_watch(conn, "cw_lord", "cw_reeve", case_id=case, day_ord=today + 50, state=stN)
    mN = stN["missions"][-1]
    mN["log"] = [{"d": today + 50, "h": 23, "r": "cw_mill", "n": "the mill-house", "w": ["cw_miller"]},
                 {"d": today + 51, "h": 14, "r": "cw_hall", "n": "the hall", "w": ["cw_miller"]},
                 {"d": today + 51, "h": 2, "r": "cw_yard", "n": "the yard", "w": []}]
    del SENT[:]
    word.send_word = fake_send
    try:
        for d in range(today + 50, today + 54):
            om.daily_step(conn, stN, d)
    finally:
        word.send_word = real_send
    nfacts = " | ".join((SENT[0] if SENT else {}).get("facts") or [])
    nfound = [x for x in (je.case_of(conn, case).get("detail_obj") or {}).get("found") or [] if x.get("k") == "watch"]
    check("narrative watch sightings emit after-dark tag + night & private-meeting sentences",
          "After dark" in nfacts and "privately" in nfacts
          and bool(nfound) and "(after dark)" in nfound[-1].get("r", ""), f"{nfacts} || {nfound}")


def main():
    print("=== case watch probe (cases C6b) ===")
    db = kuzu.Database(world_paths.db_file())
    conn = kuzu.Connection(db)
    try:
        run_all(conn)
    finally:
        del conn
        db.close()
    print(f"\n{PASS} passed, {FAIL} failed")
    sys.exit(1 if FAIL else 0)


if __name__ == "__main__":
    main()
