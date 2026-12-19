"""
calendar_probe.py - THE CALENDAR READ (calendar epic P1), backend.

Run through the runner (it hands this probe a pristine world copy):
    backend/.venv/Scripts/python.exe backend/db/run_probes.py --probe calendar_probe

Sections:
  A. the today block - shape, the long-form date
  B. the rules - a Monday/Wednesday council 09:00, the Friday moot, a quarter
     day's shire, account day, the days cap
  C. the day's order - meals 10:00/17:00 (+ second sittings), rising and
     bedtime that MOVE with the season
  D. past / today / future - a past day shows no arithmetic council (and not
     the stale 'scheduled' nodes either), only a RESOLVED node; today merges a
     resolved council as "has risen"
  E. fog of war - a secret faith's feast never leaks; birthdays are of the
     LIVING and of kin only
  F. appointments - an EventNode of type 'appointment' reads 'sent' before its
     word_at and the real answer after
"""
import datetime
import json
import os
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.dirname(HERE))
os.environ.setdefault("SOVEREIGN_NO_LLM", "1")

import kuzu  # noqa: E402
from db import world_paths  # noqa: E402
from db import calendar_view as cv  # noqa: E402
from db import finance_model as fm  # noqa: E402
from db import religion_calendar as rcal  # noqa: E402
from db import religion_catalog as catalog  # noqa: E402

PASS = 0
FAIL = 0


_PID = ''
_SEAT_FORT = ''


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


def _one(conn, q, p=None):
    r = _rows(conn, q, p)
    return r[0] if r else None


def kinds(view, iso):
    for d in view["days"]:
        if d["iso"] == iso:
            return d["entries"]
    return None


def first(entries, kind):
    for e in entries or []:
        if e["kind"] == kind:
            return e
    return None


def mint_node(conn, ev_id, typ, state, abs_minute, dur=60, detail=None,
              room_name="", fort=None, subject=None):
    """An EventNode with EVERY string column set (Kuzu law 10)."""
    conn.execute("MATCH (e:EventNode {id: $id}) DETACH DELETE e", {"id": ev_id})
    conn.execute(
        "CREATE (e:EventNode {id: $id, description: $d, type: $t, "
        "fort_id: $f, room_id: '', room_name: $rn, subject_id: $subj, "
        "target_id: '', thread_id: '', template_key: $t, state: $s, "
        "juiciness: 0, is_public: false, abs_minute: $abs, duration_min: $dur, "
        "created_date: $day, rumor_t0: 0, detail: $det})",
        {"id": ev_id, "d": f"probe {typ}", "t": typ, "rn": room_name,
         "f": _SEAT_FORT if fort is None else fort,
         "subj": _PID if subject is None else subject,
         "s": state, "abs": int(abs_minute), "dur": int(dur),
         "day": datetime.date.fromordinal(int(abs_minute) // 1440),
         "det": json.dumps(detail or {})})


def next_weekday(d, wd):
    return d + datetime.timedelta(days=(wd - d.weekday()) % 7 or 7)


def main():
    print("=== calendar probe (calendar epic P1) ===")
    db_dir = world_paths.db_file()
    print(f"world: {db_dir}")
    db = kuzu.Database(db_dir)
    conn = kuzu.Connection(db)
    try:
        run(conn)
    finally:
        del conn
        db.close()
    print(f"\n=== {PASS} passed, {FAIL} failed ===")
    sys.exit(0 if FAIL == 0 else 1)


def run(conn):
    prow = _one(conn, "MATCH (p:Character) WHERE 'Player' IN p.roles "
                      "RETURN p.id ORDER BY p.id")
    global _PID, _SEAT_FORT
    pid = prow[0]
    _PID = pid
    _SEAT_FORT = cv._seat(conn, pid)["fort_id"] or ""
    today, minute = cv._clock(conn)
    iso0 = today.isoformat()

    # ---- A. the today block ------------------------------------------------
    print("\nA. the today block")
    m = cv.month_view(conn, pid, None, 35)
    t = m["today"]
    check("today block has iso/weekday/minute/long",
          set(t) == {"iso", "weekday", "minute", "long"}, str(t))
    check("today.iso is the world date", t["iso"] == iso0, str(t))
    check("today.minute is the world minute", t["minute"] == minute, str(t))
    want = (f"{cv.WEEKDAYS[today.weekday()]}, the {cv._ordinal(today.day)} of "
            f"{cv.MONTHS[today.month - 1]}, {today.year}")
    check("today.long is the long-form date", t["long"] == want, t["long"])
    check("the long date has weekday, ordinal, month, year",
          cv.WEEKDAYS[today.weekday()] in t["long"]
          and cv.MONTHS[today.month - 1] in t["long"]
          and str(today.year) in t["long"], t["long"])
    check("default window is 35 days starting today",
          len(m["days"]) == 35 and m["days"][0]["iso"] == iso0)
    check("a day carries iso/weekday/entries",
          set(m["days"][0]) == {"iso", "weekday", "entries"})
    check("days is capped at 62",
          len(cv.month_view(conn, pid, None, 500)["days"]) == 62)
    check("2 Jan 1066 reads 'the 2nd of January'",
          cv.long_date(datetime.date(1066, 1, 2))
          == "Tuesday, the 2nd of January, 1066"
          or cv.long_date(datetime.date(1066, 1, 2)).endswith(
              "the 2nd of January, 1066"))

    # ---- B. the rules ------------------------------------------------------
    print("\nB. the rules (a future window)")
    mon = next_weekday(today, 0)
    wed = next_weekday(today, 2)
    fri = next_weekday(today, 4)
    big = cv.month_view(conn, pid, iso0, 62)
    e = first(kinds(big, mon.isoformat()), "council")
    check("a future Monday shows the council at 09:00",
          bool(e) and e.get("minute") == 540 and e.get("until") == 660, str(e))
    e = first(kinds(big, wed.isoformat()), "council")
    check("a future Wednesday shows the council", bool(e), str(e))
    e = first(kinds(big, fri.isoformat()), "moot")
    check("a future Friday shows the moot at 09:00",
          bool(e) and e.get("minute") == 540, str(e))
    check("a Friday shows no council",
          first(kinds(big, fri.isoformat()), "council") is None)
    # a quarter day: the first one on or after today, viewed on its own
    qd = None
    for i in range(0, 400):
        d = today + datetime.timedelta(days=i)
        if fm.quarter_day_of(d):
            qd = d
            break
    qv = cv.month_view(conn, pid, qd.isoformat(), 1)
    qe = qv["days"][0]["entries"]
    check("a quarter day shows the quarter day entry",
          first(qe, "quarter_day") is not None, str(qe))
    check("a quarter day shows the shire",
          first(qe, "shire") is not None, str(qe))
    # an account day (the 1st)
    first_day = None
    for i in range(0, 60):
        d = today + datetime.timedelta(days=i)
        if d.day == 1:
            first_day = d
            break
    ae = kinds(cv.month_view(conn, pid, first_day.isoformat(), 1),
               first_day.isoformat())
    check("the 1st shows the account day", first(ae, "account_day") is not None,
          str(ae))
    # entries are well-formed
    bad = [x for d in big["days"] for x in d["entries"]
           if not x.get("kind") or not x.get("title") or "mine" not in x]
    check("every entry has kind, title and mine", not bad, str(bad[:2]))

    # ---- C. the day's order ------------------------------------------------
    print("\nC. the day's order")
    dv = cv.day_view(conn, pid, mon.isoformat())
    check("day_view carries iso/weekday/sun/rows",
          {"iso", "weekday", "sun", "rows"} <= set(dv), str(set(dv)))
    check("sun has rising/bedtime/sunrise/sunset",
          set(dv["sun"]) == {"rising", "bedtime", "sunrise", "sunset"})
    meals = {r["minute"]: r for r in dv["rows"] if r["kind"] == "meal"}
    check("meals at 10:00 and 17:00", 600 in meals and 1020 in meals,
          str(sorted(meals)))
    check("second sittings at 11:00 and 18:00", 660 in meals and 1080 in meals,
          str(sorted(meals)))
    mins = [r["minute"] for r in dv["rows"]]
    check("rows are ordered by minute", mins == sorted(mins), str(mins))
    kinds_set = {r["kind"] for r in dv["rows"]}
    check("the day has rising, court, council and bedtime",
          {"rising", "court", "council", "bedtime"} <= kinds_set, str(kinds_set))
    council_row = next((r for r in dv["rows"] if r["kind"] == "council"), {})
    check("the council row sits at 09:00", council_row.get("minute") == 540,
          str(council_row))
    fv = cv.day_view(conn, pid, fri.isoformat())
    check("a Friday's order holds the moot and no council",
          any(r["kind"] == "moot" and r["minute"] == 540 for r in fv["rows"])
          and not any(r["kind"] == "council" for r in fv["rows"]))
    jan = cv.day_view(conn, pid, f"{today.year + 1}-01-15")["sun"]
    jun = cv.day_view(conn, pid, f"{today.year + 1}-06-15")["sun"]
    check("rising differs January vs June (season-moving)",
          jan["rising"] != jun["rising"], f"{jan} {jun}")
    check("bedtime differs January vs June (season-moving)",
          jan["bedtime"] != jun["bedtime"], f"{jan} {jun}")
    check("midsummer rises earlier and sleeps later than midwinter",
          jun["rising"] < jan["rising"] and jun["bedtime"] > jan["bedtime"])
    sat = next_weekday(today, 5)
    sv = cv.day_view(conn, pid, sat.isoformat())
    check("a day with no sitting still has its meals and court",
          sum(1 for r in sv["rows"] if r["kind"] == "meal") == 4
          and any(r["kind"] == "court" for r in sv["rows"]))

    # ---- D. past / today / future -----------------------------------------
    print("\nD. past, today, future")
    # the world's own minted council nodes before today are 'scheduled'
    # leftovers - a ghost; the calendar must not show them
    stale = _rows(conn, "MATCH (e:EventNode) WHERE e.type = 'council_sitting' "
                        "AND e.state <> 'resolved' AND e.abs_minute < $a "
                        "RETURN e.abs_minute ORDER BY e.abs_minute",
                  {"a": today.toordinal() * 1440})
    if stale:
        sd = datetime.date.fromordinal(int(stale[0][0]) // 1440)
        pv = cv.month_view(conn, pid, sd.isoformat(), 1)
        check("a past day with only a stale 'scheduled' node shows no council",
              first(pv["days"][0]["entries"], "council") is None,
              str(pv["days"][0]["entries"]))
    # a past Monday with NO node at all
    pm = today - datetime.timedelta(days=7 + (today.weekday() - 0) % 7 + 7)
    while pm.weekday() != 0:
        pm -= datetime.timedelta(days=1)
    for _ in range(8):
        has = _one(conn, "MATCH (e:EventNode) WHERE e.abs_minute >= $lo AND "
                         "e.abs_minute < $hi AND e.type = 'council_sitting' "
                         "RETURN e.id",
                   {"lo": pm.toordinal() * 1440, "hi": pm.toordinal() * 1440 + 1440})
        if not has:
            break
        pm -= datetime.timedelta(days=7)
    pv = cv.month_view(conn, pid, pm.isoformat(), 1)
    check("a past Monday shows NO arithmetic council",
          first(pv["days"][0]["entries"], "council") is None,
          str(pv["days"][0]["entries"]))
    check("a past day's order shows no meals (no ghosts)",
          not [r for r in cv.day_view(conn, pid, pm.isoformat())["rows"]
               if r["kind"] in ("meal", "court", "council")])
    # ...until a RESOLVED node says it was held
    mint_node(conn, "evc_probe_past_council", "council_sitting", "resolved",
              pm.toordinal() * 1440 + 540, 120, {}, room_name="Council Chamber")
    pv = cv.month_view(conn, pid, pm.isoformat(), 1)
    pe = first(pv["days"][0]["entries"], "council")
    check("a RESOLVED node makes the past council appear",
          bool(pe) and "risen" in pe["title"] and pe.get("minute") == 540,
          str(pe))
    check("the past day's order shows the held sitting",
          any(r["kind"] == "council" for r in
              cv.day_view(conn, pid, pm.isoformat())["rows"]))
    # today: the minted node refines the rule
    tn = _one(conn, "MATCH (e:EventNode) WHERE e.type = 'council_sitting' "
                    "AND e.abs_minute >= $lo AND e.abs_minute < $hi "
                    "RETURN e.id, e.abs_minute ORDER BY e.id",
              {"lo": today.toordinal() * 1440,
               "hi": today.toordinal() * 1440 + 1440})
    if tn:
        tv = cv.month_view(conn, pid, iso0, 1)["days"][0]["entries"]
        te = first(tv, "council")
        check("today's council keeps the MINTED hour",
              bool(te) and te.get("minute") == int(tn[1]) % 1440, str(te))
        conn.execute("MATCH (e:EventNode {id: $id}) SET e.state = 'resolved'",
                     {"id": tn[0]})
        te = first(cv.month_view(conn, pid, iso0, 1)["days"][0]["entries"],
                   "council")
        check("today's RESOLVED council reads as risen",
              bool(te) and "risen" in te["title"], str(te))
    else:
        mint_node(conn, "evc_probe_today_council", "council_sitting",
                  "resolved", today.toordinal() * 1440 + 540, 120)
        te = first(cv.month_view(conn, pid, iso0, 1)["days"][0]["entries"],
                   "council")
        check("today's RESOLVED council reads as risen",
              bool(te) and "risen" in te["title"], str(te))

    # Blocker #7 regression: cancelled council sittings (today & future eve-cancel) never render "The council sits"
    fut_mon = next_weekday(today, 0)
    fut_ev = "evc_probe_fut_cancelled"
    mint_node(conn, fut_ev, "council_sitting", "cancelled",
              fut_mon.toordinal() * 1440 + 540, 120, {}, room_name="Council Chamber")
    fm_e = first(cv.month_view(conn, pid, fut_mon.isoformat(), 1)["days"][0]["entries"], "council")
    fd_e = [r for r in cv.day_view(conn, pid, fut_mon.isoformat())["rows"] if r["kind"] == "council"]
    check("a future cancelled council sitting never renders 'The council sits'",
          fm_e is None and not fd_e, f"month={fm_e} day={fd_e}")
    conn.execute("MATCH (e:EventNode {id: $id}) DETACH DELETE e", {"id": fut_ev})
    canc_id = tn[0] if tn else "evc_probe_today_council"
    conn.execute("MATCH (e:EventNode {id: $id}) SET e.state = 'cancelled'", {"id": canc_id})
    tc_e = first(cv.month_view(conn, pid, iso0, 1)["days"][0]["entries"], "council")
    td_e = [r for r in cv.day_view(conn, pid, iso0)["rows"] if r["kind"] == "council"]
    check("today's cancelled council sitting never renders 'The council sits'",
          tc_e is None and not td_e, f"month={tc_e} day={td_e}")
    conn.execute("MATCH (e:EventNode {id: $id}) SET e.state = 'resolved'", {"id": canc_id})

    # ---- E. fog of war -----------------------------------------------------
    print("\nE. fog of war")
    ctx = cv._Ctx(conn, pid)
    visible = set(ctx.faiths)
    # a faith the lord does NOT keep openly, with a feast on a known date
    pick = None
    for rid in sorted(catalog.CATALOG):
        ent = catalog.CATALOG[rid]
        if ent.get("legacy") and ent.get("secret_only"):
            continue
        if rid in visible or catalog.resolve_id(rid) in {
                catalog.resolve_id(v) for v in visible}:
            continue
        has_rel = _one(conn, "MATCH (r:ReligionNode {id: $id}) RETURN r.id",
                       {"id": rid})
        fests = ent.get("holy_days", {}).get("festivals", [])
        if not has_rel or not fests:
            continue
        for f in fests:
            # a date no VISIBLE faith also keeps
            if any(rcal.feasts_for(v, datetime.date(2001, f["month"], f["day"]))
                   for v in visible):
                continue
            pick = (rid, f)
            break
        if pick:
            break
    if pick:
        rid, f = pick
        conn.execute("MATCH (c:Character {id: $c}), (r:ReligionNode {id: $r}) "
                     "CREATE (c)-[:SECRETLY_FOLLOWS]->(r)",
                     {"c": pid, "r": rid})
        fd = datetime.date(today.year + 1, f["month"], f["day"])
        fv = cv.month_view(conn, pid, fd.isoformat(), 1)["days"][0]["entries"]
        check(f"a secret faith's feast ({f['name']}) does not leak",
              not any(x["kind"] == "feast" and x["title"] == f["name"]
                      for x in fv), str(fv))
        ctx2 = cv._Ctx(conn, pid)
        check("the secret faith is not among the faiths read",
              catalog.resolve_id(rid) not in
              {catalog.resolve_id(x) for x in ctx2.faiths},
              str(ctx2.faiths))
    else:
        check("the code path reads only the open and county faith",
              len(ctx.faiths) <= 2)
    # an OPEN faith's feast does show
    shown = None
    for fid in ctx.faiths:
        fests = catalog.get(fid)["holy_days"].get("festivals", [])
        if fests:
            shown = (fid, fests[0])
            break
    if shown:
        f = shown[1]
        fd = datetime.date(today.year + 1, f["month"], f["day"])
        fv = cv.month_view(conn, pid, fd.isoformat(), 1)["days"][0]["entries"]
        check(f"the open/county faith's feast ({f['name']}) shows",
              any(x["kind"] == "feast" and x["title"] == f["name"] for x in fv),
              str(fv))
    # birthdays: a living kin of the player
    kin = [k for k in ctx.kin if k["word"] != "self"]
    check("the player has a living kin with a birth date", bool(kin))
    if kin:
        k = kin[0]
        bd = today + datetime.timedelta(days=3)
        conn.execute("MATCH (c:Character {id: $id}) SET c.dob = $d",
                     {"id": k["cid"],
                      "d": datetime.date(today.year - 30, bd.month, bd.day)})
        bv = cv.month_view(conn, pid, bd.isoformat(), 1)["days"][0]["entries"]
        be = [x for x in bv if x["kind"] == "birthday"
              and any(w["cid"] == k["cid"] for w in x.get("who", []))]
        check("a living kin's birthday appears", len(be) == 1, str(bv))
        check("the birthday names the kin and the age",
              bool(be) and k["name"] in be[0]["title"] and "30" in be[0]["title"],
              str(be))
        conn.execute("MATCH (c:Character {id: $id}) SET c.is_dead = true",
                     {"id": k["cid"]})
        bv = cv.month_view(conn, pid, bd.isoformat(), 1)["days"][0]["entries"]
        check("a dead soul's birthday is silent",
              not any(x["kind"] == "birthday"
                      and any(w["cid"] == k["cid"] for w in x.get("who", []))
                      for x in bv), str(bv))
    # a stranger's birthday never shows
    stranger = _one(conn, "MATCH (c:Character) WHERE c.id <> $p AND "
                          "coalesce(c.is_dead, false) = false RETURN c.id "
                          "ORDER BY c.id DESC LIMIT 1", {"p": pid})
    kin_ids = {x["cid"] for x in ctx.kin}
    if stranger and stranger[0] not in kin_ids:
        bd = today + datetime.timedelta(days=5)
        conn.execute("MATCH (c:Character {id: $id}) SET c.dob = $d",
                     {"id": stranger[0],
                      "d": datetime.date(today.year - 40, bd.month, bd.day)})
        bv = cv.month_view(conn, pid, bd.isoformat(), 1)["days"][0]["entries"]
        check("a stranger's birthday does not show",
              not any(x["kind"] == "birthday"
                      and any(w["cid"] == stranger[0] for w in x.get("who", []))
                      for x in bv), str(bv))

    # ---- F. appointments ---------------------------------------------------
    print("\nF. appointments")
    guest = _one(conn, "MATCH (c:Character) WHERE c.id <> $p AND "
                       "coalesce(c.is_dead, false) = false RETURN c.id "
                       "ORDER BY c.id LIMIT 1", {"p": pid})[0]
    ctx = cv._Ctx(conn, pid)
    appt_day = today + datetime.timedelta(days=2)
    at = appt_day.toordinal() * 1440 + 14 * 60
    word_future = ctx.now_abs + 600          # word has not yet reached him
    detail = {"invitees": [guest], "answers": {guest: "yes"},
              "answer_lines": {guest: "I shall be there."},
              "word_at": word_future, "purpose": "A word about the mill"}
    mint_node(conn, "evc_probe_appt", "appointment", "scheduled", at, 60,
              detail, room_name="Great Hall")
    av = cv.month_view(conn, pid, appt_day.isoformat(), 1)["days"][0]["entries"]
    ae = first(av, "appointment")
    check("an appointment EventNode shows as kind 'appointment'", bool(ae),
          str(av))
    check("it carries minute 14:00, the room, the ref and mine",
          bool(ae) and ae["minute"] == 840 and ae.get("place") == "Great Hall"
          and ae.get("ref") == "evc_probe_appt" and ae["mine"] is True, str(ae))
    w = (ae or {}).get("who") or [{}]
    check("before word_at the invitee's answer is 'sent'",
          w[0].get("cid") == guest and w[0].get("answer") == "sent", str(w))
    check("before word_at the answer line does not leak", "line" not in w[0])
    detail["word_at"] = ctx.now_abs - 5      # the word has come
    mint_node(conn, "evc_probe_appt", "appointment", "scheduled", at, 60,
              detail, room_name="Great Hall")
    av = cv.month_view(conn, pid, appt_day.isoformat(), 1)["days"][0]["entries"]
    w = (first(av, "appointment") or {}).get("who") or [{}]
    check("after word_at the real answer shows",
          w[0].get("answer") == "yes", str(w))
    # an undecided invitee stays 'sent' even after word_at
    detail["answers"] = {}
    mint_node(conn, "evc_probe_appt", "appointment", "scheduled", at, 60,
              detail, room_name="Great Hall")
    av = cv.month_view(conn, pid, appt_day.isoformat(), 1)["days"][0]["entries"]
    w = (first(av, "appointment") or {}).get("who") or [{}]
    check("an invitee who has not answered stays 'sent'",
          w[0].get("answer") == "sent", str(w))
    dv = cv.day_view(conn, pid, appt_day.isoformat())
    check("the day's order lists the appointment at 14:00",
          any(r["kind"] == "appointment" and r["minute"] == 840
              for r in dv["rows"]))
    # a cancelled appointment is gone from the future
    mint_node(conn, "evc_probe_appt", "appointment", "cancelled", at, 60,
              detail, room_name="Great Hall")
    av = cv.month_view(conn, pid, appt_day.isoformat(), 1)["days"][0]["entries"]
    check("a cancelled appointment does not show",
          first(av, "appointment") is None)
    # a resolved one in the past shows (what was held)
    past_at = (today - datetime.timedelta(days=2)).toordinal() * 1440 + 15 * 60
    mint_node(conn, "evc_probe_appt_past", "appointment", "resolved", past_at,
              60, {"invitees": [guest], "answers": {guest: "yes"},
                   "word_at": past_at - 1000}, room_name="Great Hall")
    pd = (today - datetime.timedelta(days=2)).isoformat()
    pe = first(cv.month_view(conn, pid, pd, 1)["days"][0]["entries"],
               "appointment")
    check("a resolved past appointment shows what was held", bool(pe), str(pe))

    # ---- fix batch: other keeps' sittings, and the unseen belly -----------
    print("\nF. a stranger's sitting and a hidden pregnancy do not show")
    far = (today - datetime.timedelta(days=3))
    mint_node(conn, "evc_probe_far_council", "council_sitting", "resolved",
              far.toordinal() * 1440 + 540, 120, {}, room_name="Far Hall",
              fort="fort_probe_elsewhere")
    fe_ = cv.month_view(conn, pid, far.isoformat(), 1)["days"][0]["entries"]
    check("a resolved council at ANOTHER fort on a past day does not show",
          first(fe_, "council") is None, str(fe_))
    mint_node(conn, "evc_probe_far_appt", "appointment", "resolved",
              far.toordinal() * 1440 + 600, 60, {}, room_name="Far Hall",
              subject="someone_else")
    fe_ = cv.month_view(conn, pid, far.isoformat(), 1)["days"][0]["entries"]
    check("another man's appointment does not show",
          first(fe_, "appointment") is None, str(fe_))
    conn.execute("MATCH (e:EventNode) WHERE e.id IN "
                 "['evc_probe_far_council', 'evc_probe_far_appt'] "
                 "DETACH DELETE e")
    from db import lifecycle_engine as lc
    wife = _one(conn, "MATCH (c:Character) WHERE c.gender = 'Female' AND "
                      "c.id <> $p RETURN c.id ORDER BY c.id", {"p": pid})
    if wife:
        ctx = cv._Ctx(conn, pid)
        ctx.kin = [{"cid": wife[0], "word": "wife", "family": True}]
        real = lc.pregnancy_of
        due = today + datetime.timedelta(days=200)
        try:
            lc.pregnancy_of = lambda c, cid: {
                "known": True, "shows": False, "due": due}
            titles = [t for (_o, t, _w) in ctx._deadlines()]
            check("a wife's pregnancy that is known but not showing is hidden",
                  not any("due" in t for t in titles), str(titles))
            lc.pregnancy_of = lambda c, cid: {
                "known": True, "shows": True, "due": due}
            titles = [t for (_o, t, _w) in ctx._deadlines()]
            check("a showing pregnancy appears",
                  any("child is due" in t for t in titles), str(titles))
        finally:
            lc.pregnancy_of = real

    # WEDDINGS ONLY OF PEOPLE HE CAN NAME (orchestrator, 2026-11-10): two souls under his roof
    # whom he cannot put a name to are betrothed; their wedding is not in his calendar. Once he
    # can name ONE of them it is, naming that one only; both, and both are named.
    from db import name_knowledge as nk
    from db import knights as _kn
    ctxw = cv._Ctx(conn, pid)
    fort_w = ctxw.seat.get("fort_id") or ""
    pair = []
    if fort_w:
        from db.roster import fort_roster
        named0 = nk.named_set(conn, pid) or set()
        kin0 = {k["cid"] for k in ctxw.kin}
        cand = [r["id"] for r in fort_roster(conn, fort_w, deep=True)
                if r.get("id") and r["id"] != pid and r["id"] not in kin0]
        free = [c for c in sorted(cand) if not _rows(
            conn, "MATCH (a:Character {id: $c})-[:BETROTHED_TO]-(b:Character) RETURN b.id", {"c": c})]
        pair = free[:2]
    if len(pair) == 2:
        a_id, b_id = pair
        names = {r[0]: r[1] for r in _rows(
            conn, "MATCH (c:Character) WHERE c.id IN $i RETURN c.id, c.name", {"i": pair})}
        wed = today + datetime.timedelta(days=30)
        for x in pair:
            conn.execute("MATCH (p:Character {id: $p})-[r:KNOWS_NAME]->(c:Character {id: $c}) DELETE r",
                         {"p": pid, "c": x})
        conn.execute("MATCH (x:Character {id: $a}), (y:Character {id: $b}) "
                     "CREATE (x)-[:BETROTHED_TO {wed_day: $d}]->(y)", {"a": a_id, "b": b_id, "d": wed})

        def _wed_titles():
            c = cv._Ctx(conn, pid)
            return [t for (_o, t, _w) in c._weddings()
                    if names[a_id] in t or names[b_id] in t]
        t0 = _wed_titles()
        check("a wedding of two household souls he cannot name is not in his calendar", not t0, str(t0))
        nk.ensure_knows_name(conn, pid, a_id, "probe", 0)
        t1 = _wed_titles()
        check("once he can name one of them it is there, naming that one only",
              len(t1) == 1 and names[a_id] in t1[0] and names[b_id] not in t1[0], str(t1))
        nk.ensure_knows_name(conn, pid, b_id, "probe", 0)
        t2 = _wed_titles()
        check("and both once he can name both",
              len(t2) == 1 and names[a_id] in t2[0] and names[b_id] in t2[0], str(t2))
    else:
        check("the seat has two unbetrothed household souls to stage a wedding with", False, str(pair))

    # ---- G. the seat town's day of rest -------------------------------------
    print("\nG. the day of rest at the seat town")
    from db import holy_day
    if not cv._Ctx(conn, pid).market_sid:
        print("SKIP: no seat town on this world")
    else:
        real = holy_day.place_faith
        try:
            for rid, wd, text in (("rel_catholic", 6, "the shops shut"),
                                  ("rel_sunni", 4, "(the office at 12:00)")):
                holy_day.place_faith = lambda _c, _s, _r=rid: _r
                on = next_weekday(today, wd)
                off = on + datetime.timedelta(days=1)
                e_on = first(cv.month_view(conn, pid, on.isoformat(), 1)["days"][0]["entries"], "rest_day")
                e_off = first(cv.month_view(conn, pid, off.isoformat(), 1)["days"][0]["entries"], "rest_day")
                check(f"{rid}: the day of rest is listed on its weekday, with its words",
                      e_on is not None and e_on["title"].startswith("The day of rest at ")
                      and e_on["title"].endswith(text), str(e_on))
                check(f"{rid}: and not on the day after", e_off is None, str(e_off))
                check(f"{rid}: it is a list entry (no minute)", e_on is not None and "minute" not in e_on)
            for rid in ("rel_cathar", "rel_tengri"):
                holy_day.place_faith = lambda _c, _s, _r=rid: _r
                seen = [first(d["entries"], "rest_day")
                        for d in cv.month_view(conn, pid, today.isoformat(), 14)["days"]]
                check(f"{rid}: no day of rest is ever listed (secret / no weekly day)",
                      not any(seen), str(seen))
        finally:
            holy_day.place_faith = real


if __name__ == "__main__":
    main()
