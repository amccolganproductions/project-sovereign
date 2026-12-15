"""
calendar_towns_probe.py - THE CALENDAR'S THREE REEVE'S ENTRIES (Towns missing pieces, B9), backend.

Run through the runner (it hands this probe a pristine world copy):
    backend/.venv/Scripts/python.exe backend/db/run_probes.py --probe calendar_towns_probe

  A. merchant - a staying merchant's arrival and leaving days in a town of his own lands
     (econ_state["merchant_stays"]); a stay in a town outside his lands shows nothing
  B. work - the expected finish of the work in hand in his own county lands on the weekly works
     day (d_ord % 7 == 3), remaining weeks = max(1, weeks needed - weeks done); a STALLED work shows
     once, on today, with no date
  C. promised - a matter he deferred to a day reads "You said you would hear <matter>" on that
     day; a deferral outside the viewed days costs NO docket call (cached_docket counted)
"""
import datetime
import os
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.dirname(HERE))
os.environ.setdefault("SOVEREIGN_NO_LLM", "1")

import kuzu  # noqa: E402
from db import world_paths  # noqa: E402
from db import calendar_view as cv  # noqa: E402
from db import econ  # noqa: E402
from db import finance_works as fw  # noqa: E402
from db import matters  # noqa: E402
from db import merchant_stay as ms  # noqa: E402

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


def _rows(conn, q, p=None):
    res = conn.execute(q, p or {})
    out = []
    while res.has_next():
        out.append(res.get_next())
    return out


def entries(view, d, kind):
    iso = d.isoformat() if hasattr(d, "isoformat") else d
    for day in view["days"]:
        if day["iso"] == iso:
            return [e for e in day["entries"] if e["kind"] == kind]
    return []


def all_of(view, kind):
    return [(day["iso"], e) for day in view["days"] for e in day["entries"] if e["kind"] == kind]


def main():
    print("=== calendar towns probe (B9) ===")
    db = kuzu.Database(world_paths.db_file())
    conn = kuzu.Connection(db)
    try:
        run(conn)
    finally:
        del conn
        db.close()
    print(f"\n=== {PASS} passed, {FAIL} failed ===")
    sys.exit(0 if FAIL == 0 else 1)


def run(conn):
    pid = _rows(conn, "MATCH (p:Character) WHERE 'Player' IN p.roles RETURN p.id ORDER BY p.id")[0][0]
    ctx = cv._Ctx(conn, pid)
    today = ctx.today
    t0 = today.toordinal()
    own = ctx._own_counties()
    check("the lord has lands", bool(own), str(own))
    from db import clergy_gen
    town = clergy_gen._county_town(conn, own[0])
    check("his seat county has a town", bool(town), str(town))
    sid, tname = town[0], town[1]

    # a town OUTSIDE his lands: any settlement whose county is not one of his
    outside = ""
    for (lid,) in _rows(conn, "MATCH (l:LocationNode) WHERE l.type IN ['Settlement','Village'] "
                              "RETURN l.id ORDER BY l.id"):
        if ms.county_of(conn, lid) not in own:
            outside = lid
            break
    check("the world has a town outside his lands", bool(outside))
    out_name = _rows(conn, "MATCH (l:LocationNode {id: $i}) RETURN l.name", {"i": outside})[0][0]

    # ---- A. merchant
    print("\nA. merchant")
    st = econ.load(conn)
    st["merchant_stays"] = {
        "mer_in": {"dst_sid": sid, "arrive_day": t0 + 3, "depart_day": t0 + 5, "good": "wool_sack"},
        "mer_out": {"dst_sid": outside, "arrive_day": t0 + 4, "depart_day": t0 + 6, "good": "salt_sack"},
    }
    econ.save_real(conn, st)
    v = cv.month_view(conn, pid, today.isoformat(), 35)
    arr = entries(v, datetime.date.fromordinal(t0 + 3), "merchant")
    dep = entries(v, datetime.date.fromordinal(t0 + 5), "merchant")
    check("arrival day shows the merchant at his town",
          len(arr) == 1 and "arrives" in arr[0]["title"] and tname in arr[0]["title"], str(arr))
    check("the good is read by its catalog NAME, never the internal key (F5)",
          len(arr) == 1 and "_" not in arr[0]["title"] and "with wool " in arr[0]["title"], str(arr))
    check("leaving day shows him leaving", len(dep) == 1 and "leaves" in dep[0]["title"], str(dep))
    check("a staying day between shows nothing",
          not entries(v, datetime.date.fromordinal(t0 + 4), "merchant"))
    check("nothing from a town outside his lands",
          not any(out_name and out_name in e["title"] for _i, e in all_of(v, "merchant"))
          and len(all_of(v, "merchant")) == 2, str(all_of(v, "merchant")))

    # ---- B. work
    print("\nB. work")
    co = own[0]
    blob = fw._county_blob(conn, co)
    works = fw.works_of(blob)
    spec = fw.WORKS["mill"]
    works["active"] = {"key": "mill", "paid_half": 0, "weeks_done": 4, "stalled": 0, "started_day": t0,
                       "months": int(spec["months"]), "inst_d": int(spec["inst_d"]), "weeks": 6,
                       "inst_n": 1, "inst_month": fw._month_key_of_ord(t0), "materials": {}, "got": {}}
    fw._save_works(conn, co, works)
    needed = fw._weeks_needed(conn, co, dict(spec, weeks=6))
    rem = max(1, needed - 4)
    nxt = t0 + (3 - t0) % 7
    cursor = fw._load_state(conn).get("works_week") or {}
    if int(cursor.get(co, -1)) >= nxt // 7:
        nxt += 7
    want = nxt + (rem - 1) * 7
    check("the window reaches the finish", want - t0 < 62, f"want-t0={want - t0}")
    v = cv.month_view(conn, pid, today.isoformat(), 62)
    ws = all_of(v, "work")
    check("one work entry, on the right works day",
          len(ws) == 1 and ws[0][0] == datetime.date.fromordinal(want).isoformat()
          and want % 7 == 3, f"{ws} want={datetime.date.fromordinal(want)}")
    check("it says expected", bool(ws) and "expected" in ws[0][1]["title"], str(ws))
    works["active"]["stalled"] = 1
    fw._save_works(conn, co, works)
    v = cv.month_view(conn, pid, today.isoformat(), 62)
    ws = all_of(v, "work")
    check("a stalled work shows once, on today, with no date",
          len(ws) == 1 and ws[0][0] == today.isoformat() and "stalled" in ws[0][1]["title"]
          and "expected" not in ws[0][1]["title"], str(ws))
    works["active"] = None
    fw._save_works(conn, co, works)
    check("no work in hand, no entry", not all_of(cv.month_view(conn, pid, today.isoformat(), 62), "work"))

    # ---- C. promised
    print("\nC. promised")
    calls = {"n": 0}
    real = matters.cached_docket

    def counting(conn_, pid_=None):
        calls["n"] += 1
        return [{"id": "mx_near", "line": "the tanners' plea"}, {"id": "mx_far", "line": "the far matter"}]

    matters.cached_docket = counting
    try:
        r = matters.defer(conn, "mx_far", t0 + 50, today=t0)
        check("far deferral set", r.get("ok"), str(r))
        v = cv.month_view(conn, pid, today.isoformat(), 35)
        check("a deferral outside the month costs no docket call", calls["n"] == 0, f"calls={calls['n']}")
        check("and shows nothing", not all_of(v, "promised"))
        r = matters.defer(conn, "mx_near", t0 + 6, today=t0)
        v = cv.month_view(conn, pid, today.isoformat(), 35)
        pr = entries(v, datetime.date.fromordinal(t0 + 6), "promised")
        check("a deferral in the month shows on its day",
              len(pr) == 1 and pr[0]["title"] == "You said you would hear the tanners' plea", str(pr))
        check("the promised line carries its matter's id (the sheet opens the Matters folio on it, F5)",
              len(pr) == 1 and pr[0].get("matter_id") == "mx_near", str(pr))
        check("the docket was asked once for the whole view", calls["n"] == 1, f"calls={calls['n']}")
        check("the far one is not in this month", len(all_of(v, "promised")) == 1)
    finally:
        matters.cached_docket = real


if __name__ == "__main__":
    main()
