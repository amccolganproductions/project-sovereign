"""
towns_book_probe.py - probe for the Towns book's view (db/towns_book.py, GET /api/towns/book).

Run through the runner (it hands this probe a pristine world copy):
    backend/.venv/Scripts/python.exe backend/db/run_probes.py --probe towns_book_probe

Checks:
  T1. the view lists exactly the seat county's Settlement and Village nodes, the seat first;
  T2. with no `town_reports` in the finance state, every `report` is null;
  T3. a `town_reports` entry written by hand and saved with the finance engine's own save comes
      back with exactly those figures and their fmt_lsd strings, dated as the ledger dates;
  T4. `said_due_d` and a skim in `render_rides` never appear anywhere in the payload (JSON text);
  T5. a head the lord does not know has name == "" (and the report's by_name too); after a
      KNOWS_NAME edge is added the name appears;
  T6. a place whose HEADS edge is gone gives head: null;
  T7. next_account is a 1st of a month after today.
  T12. a place's `fortune` (town_growth's monthly stamp on its blob) is null until stamped, then
      crosses as stamped on the list and the drill-in alike; an unknown state is not shown.
"""
import datetime
import json
import os
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.dirname(HERE))
os.environ.setdefault("SOVEREIGN_NO_LLM", "1")

import kuzu  # noqa: E402
from db import econ  # noqa: E402
from db import finance_engine as fe  # noqa: E402
from db import finance_model as fm  # noqa: E402
from db import name_knowledge  # noqa: E402
from db import reeves  # noqa: E402
from db import render_ride  # noqa: E402
from db import towns_book  # noqa: E402
from db import world_paths  # noqa: E402

PASS = 0
FAIL = 0

SAID_DUE = 987613      # a figure that must never leave the server
SKIM = 4321977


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


def _forget(conn, pid, cid):
    """The lord forgets this soul: his KNOWS_NAME and HAS_MET edges to him go (directed deletes)."""
    for q in ("MATCH (a:Character {id: $a})-[r:KNOWS_NAME]->(b:Character {id: $b}) DELETE r",
              "MATCH (a:Character {id: $a})-[r:HAS_MET]->(b:Character {id: $b}) DELETE r",
              "MATCH (b:Character {id: $b})-[r:HAS_MET]->(a:Character {id: $a}) DELETE r"):
        try:
            conn.execute(q, {"a": pid, "b": cid})
        except Exception as exc:
            print(f"  (forget step skipped: {exc})")


def run_probe(conn):
    row = _one(conn, "MATCH (c:Character) WHERE 'Player' IN c.roles RETURN c.id ORDER BY c.id LIMIT 1")
    if not row:
        print("SKIP: no player on this world")
        return
    pid = row[0]
    county = render_ride.seat_county(conn, pid)
    if not county:
        print("SKIP: the player has no seat county on this world")
        return
    truth = _rows(conn,
                  "MATCH (co:LocationNode {id: $id})-[:CONTAINS]->(s:LocationNode) "
                  "WHERE s.type = 'Settlement' OR s.type = 'Village' RETURN s.id, s.type, s.blob "
                  "ORDER BY s.id", {"id": county})
    if not truth:
        print("SKIP: the seat county holds no town or village")
        return
    for sid, _t, _b in truth:
        reeves.reeve_of(conn, sid, create=True)      # the fixture: every place has a head (on the copy)

    print("\nT1. the places")
    v = towns_book.view(conn, pid)
    ids = [p["id"] for p in v["places"]]
    check("T1: county id is the seat county", (v.get("county") or {}).get("id") == county, v.get("county"))
    check("T1: exactly the seat county's Settlement and Village nodes",
          sorted(ids) == sorted(r[0] for r in truth) and len(ids) == len(set(ids)),
          f"{ids} vs {[r[0] for r in truth]}")
    seats = [p["id"] for p in v["places"] if p["seat"]]
    check("T1: one seat, listed first", len(seats) == 1 and ids[0] == seats[0], f"seats={seats}")
    towns = [r for r in truth if r[1] == "Settlement"]
    if towns:
        check("T1: the seat is a town where the county has one",
              any(r[0] == seats[0] for r in towns), seats)
    check("T1: kinds are City/Town/Village",
          all(p["kind"] in ("City", "Town", "Village") for p in v["places"]),
          [p["kind"] for p in v["places"]])
    check("T1: villages are kind Village",
          all((p["kind"] == "Village") == (dict((r[0], r[1]) for r in truth)[p["id"]] == "Village")
              for p in v["places"]))
    check("T1: every place has a market day within the week",
          all(p["market"] and p["market"]["next_day_iso"] for p in v["places"]))

    print("\nT8. the day of rest and the market weekday (customs the lord knows)")
    from db import holy_day
    from db.schedule_model import market_weekday
    names = towns_book.WEEKDAYS
    for p in v["places"]:
        check(f"T8: market weekday matches the game's rule ({p['name']})",
              p["market"]["weekday_s"] == names[market_weekday(p["id"])], p["market"])
    real = holy_day.place_faith
    try:
        for rid, want in (("rel_catholic", ("Sunday", True)),
                          ("rel_sunni", ("Friday", False)),
                          ("rel_cathar", None), ("rel_tengri", None)):
            holy_day.place_faith = lambda _c, _s, _r=rid: _r
            rows8 = towns_book.view(conn, pid)["places"]
            got = [(p["rest"]["weekday_s"], p["rest"]["full"]) if p["rest"] else None for p in rows8]
            check(f"T8: {rid} rest = {want} in every place", all(g == want for g in got), got)
    finally:
        holy_day.place_faith = real

    print("\nT2. no reports")
    st = fe._load_state(conn)
    st.pop("town_reports", None)
    st.pop("render_rides", None)
    fe._save_state(conn, st)
    v = towns_book.view(conn, pid)
    check("T2: every report is null", all(p["report"] is None for p in v["places"]),
          [p["report"] for p in v["places"]])

    print("\nT3/T4. a written report")
    today_ord, today = econ.world_date(conn)
    first = v["places"][0]
    head = first["head"] or {}
    hcid = head.get("cid") or ""
    day = today_ord - 3
    entry = {"day": day, "by": hcid, "mkey": datetime.date.fromordinal(day).strftime("%Y-%m"),
             "render_d": 4567, "robbed_d": 250, "said_due_d": SAID_DUE, "prev_render_d": 3990}
    st = fe._load_state(conn)
    st["town_reports"] = {first["id"]: dict(entry)}
    second = v["places"][1] if len(v["places"]) > 1 else None
    if second:
        st["town_reports"][second["id"]] = {"day": day, "by": (second["head"] or {}).get("cid") or "",
                                            "mkey": entry["mkey"], "render_d": 0, "robbed_d": 0,
                                            "said_due_d": SAID_DUE + 1, "prev_render_d": None}
    st["render_rides"] = {"mkey": entry["mkey"], "county": county, "day": day,
                          "towns": {first["id"]: {"name": first["name"], "style": "Reeve", "head": hcid,
                                                  "share_d": SAID_DUE + SKIM, "robbed_d": 250,
                                                  "skim_d": SKIM, "delivered_d": 4567, "outlaw": ""}}}
    fe._save_state(conn, st)
    v = towns_book.view(conn, pid)
    rep = next(p for p in v["places"] if p["id"] == first["id"])["report"] or {}
    dd = datetime.date.fromordinal(day)
    want = {"day": day, "date_s": f"{dd.day} {fm.MONTH_NAMES[dd.month - 1]} {dd.year}",
            "by_cid": hcid, "render_d": 4567, "render_s": fm.fmt_lsd(4567),
            "prev_render_d": 3990, "prev_render_s": fm.fmt_lsd(3990),
            "robbed_d": 250, "robbed_s": fm.fmt_lsd(250)}
    bad = {k: (rep.get(k), w) for k, w in want.items() if rep.get(k) != w}
    check("T3: the report's figures and strings", not bad, bad)
    check("T3: by_style is the place's style", rep.get("by_style") == head.get("style"), rep)
    check("T3: no other key", set(rep) == set(want) | {"by_style", "by_name"}, sorted(rep))
    if second:
        r2 = next(p for p in v["places"] if p["id"] == second["id"])["report"] or {}
        check("T3: a first report has no month before",
              r2.get("prev_render_d") is None and r2.get("prev_render_s") is None
              and r2.get("render_s") == "0d", r2)
    others = [p for p in v["places"] if p["id"] not in (first["id"], (second or {}).get("id"))]
    check("T3: places with no entry keep a null report", all(p["report"] is None for p in others))
    text = json.dumps(v)
    for needle in ("said_due", "skim", "render_rides", "share_d", "delivered_d", "outlaw",
                   str(SAID_DUE), str(SAID_DUE + 1), str(SKIM), str(SAID_DUE + SKIM)):
        check(f"T4: '{needle}' never in the payload", needle not in text)

    print("\nT5. the name knowledge")
    if hcid:
        hname = (_one(conn, "MATCH (c:Character {id: $id}) RETURN c.name", {"id": hcid}) or [""])[0] or ""
        _forget(conn, pid, hcid)
        v = towns_book.view(conn, pid)
        p0 = next(p for p in v["places"] if p["id"] == first["id"])
        check("T5: an unknown head has name ''", p0["head"]["name"] == "" and p0["head"]["known"] is False,
              p0["head"])
        check("T5: an unknown reporter has by_name ''", (p0["report"] or {}).get("by_name") == "", p0["report"])
        check("T5: the unknown head's name is nowhere in the payload",
              not hname or hname not in json.dumps(v), hname)
        name_knowledge.ensure_knows_name(conn, pid, hcid, "probe", today_ord * 1440)
        v = towns_book.view(conn, pid)
        p0 = next(p for p in v["places"] if p["id"] == first["id"])
        check("T5: after KNOWS_NAME the name appears",
              p0["head"]["name"] == hname and p0["head"]["known"] is True
              and (p0["report"] or {}).get("by_name") == hname, (p0["head"], hname))
    else:
        check("T5: the first place has a head to test", False, first)

    print("\nT6. a place with no head")
    target = (v["places"][-1] if len(v["places"]) > 1 else v["places"][0])["id"]
    conn.execute("MATCH (:Character)-[h:HEADS]->(l:LocationNode {id: $s}) DELETE h", {"s": target})
    v = towns_book.view(conn, pid)
    pt = next(p for p in v["places"] if p["id"] == target)
    check("T6: head is null", pt["head"] is None, pt["head"])

    print("\nT7. the next account")
    na = v["next_account"] or {}
    try:
        nd = datetime.date.fromisoformat(na.get("day_iso") or "")
    except Exception:
        nd = None
    check("T7: next account is a 1st after today", nd is not None and nd > today and nd.day == 1
          and (nd - today).days <= 31, na)
    check("T7: its date string is the ledger's",
          nd is not None and na.get("date_s") == f"{nd.day} {fm.MONTH_NAMES[nd.month - 1]} {nd.year}", na)

    print("\nT9. seen with your own eyes (the lord's visit, Living Towns 7b)")
    from db import render_ride as _rr9
    v9 = towns_book.view(conn, pid)
    town9 = next((p for p in v9["places"] if p.get("kind") != "Village"), v9["places"][0])
    ent = _rr9.record_town_seen(conn, pid, town9["id"])
    check("T9: a visit to his own town is recorded", isinstance(ent, dict) and "day" in ent, ent)
    p9 = next(p for p in towns_book.view(conn, pid)["places"] if p["id"] == town9["id"])
    rep9 = p9.get("report") or {}
    check("T9: the book now shows what he saw, dated",
          rep9.get("by") == "seen" and "own eyes" in (rep9.get("by_s") or ""), rep9)
    check("T9: a node that is not one of his towns records nothing",
          _rr9.record_town_seen(conn, pid, "no_such_place_t9") is None)
    check("T9: the sight carries WHO saw it and in WHICH month",
          ent.get("lord") == pid and bool(ent.get("mkey")), ent)

    print("\nT10. the sight is set beside the account only in the SAME month, and only the lord's own")
    fs = fe._load_state(conn)
    sid10 = town9["id"]
    MK, MK2 = "1066-04", "1066-03"
    fs.setdefault("town_reports", {})[sid10] = {"day": 100, "by": "", "mkey": MK, "render_d": 100,
                                                "robbed_d": 0, "said_due_d": 100, "prev_render_d": None}

    def _seen(lord, mkey, render):
        fs.setdefault("town_seen", {})[sid10] = {"day": 99, "lord": lord, "mkey": mkey,
                                                 "figures": {"render_d": render, "robbed_d": 0,
                                                             "prev_render_d": None}}
        fe._save_state(conn, fs)
        return next(p for p in towns_book.view(conn, pid)["places"] if p["id"] == sid10)

    pl = _seen(pid, MK, 250)
    check("T10: the same month, his own eyes, a different sum: both are shown",
          pl.get("seen") is not None and pl.get("reported") is not None, pl)
    pl = _seen(pid, MK2, 250)
    check("T10: a sight of ANOTHER month is not set beside the account (no crooked reeve by it)",
          pl.get("seen") is None and pl.get("reported") is None, pl)
    pl = _seen("some_dead_predecessor", MK, 250)
    check("T10: a sight his predecessor made is not 'your own eyes' (the report is the account)",
          pl.get("seen") is None and (pl.get("report") or {}).get("by") != "seen", pl)
    fs["town_seen"].pop(sid10, None)
    fs["town_reports"].pop(sid10, None)
    fe._save_state(conn, fs)

    print("\nT11. each place carries the town's dealt character as DATA (towns-m2m6 F4)")
    import json as _json
    import time as _time
    from db import town_character as tch
    for sid, _t, braw in truth:       # a cold book: nothing dealt yet
        b = _json.loads(braw) if braw else {}
        b.pop("character", None)
        conn.execute("MATCH (l:LocationNode {id: $i}) SET l.blob = $b",
                     {"i": sid, "b": _json.dumps(b)})
    t0 = _time.perf_counter()
    v11 = towns_book.view(conn, pid)
    cold = _time.perf_counter() - t0
    t0 = _time.perf_counter()
    v11b = towns_book.view(conn, pid)
    warm = _time.perf_counter() - t0
    print(f"  [timing] {len(v11['places'])} places: cold (deals every character) {cold:.3f}s, warm {warm:.3f}s")
    check("T11: every place has a character dict and its fact lines",
          all(isinstance(p.get("character"), dict) and p["character"].get("trade")
              and isinstance(p.get("character_lines"), list) and p["character_lines"]
              for p in v11["places"]),
          [(p["id"], p.get("character_lines")) for p in v11["places"]][:3])
    check("T11: the lines are the town's facts, and a second open deals nothing new",
          all(p["character_lines"] == tch.facts(conn, p["id"]) for p in v11["places"])
          and [p["character"] for p in v11["places"]] == [p["character"] for p in v11b["places"]])

    print("\nT12. the fortune town_growth stamps crosses to the book as stamped, and only then")

    def _blob_of(sid):
        r = _one(conn, "MATCH (l:LocationNode {id: $i}) RETURN l.blob", {"i": sid})
        return _json.loads(r[0]) if r and r[0] else {}

    def _set_blob(sid, b):
        conn.execute("MATCH (l:LocationNode {id: $i}) SET l.blob = $b", {"i": sid, "b": _json.dumps(b)})

    for sid, _t, _b in truth:            # no place stamped yet: nothing is shown, nothing made up
        b = _blob_of(sid)
        b.pop("fortune", None)
        _set_blob(sid, b)
    v12 = towns_book.view(conn, pid)
    check("T12: with no stamp, every place's fortune is null",
          all("fortune" in p and p["fortune"] is None for p in v12["places"]),
          [(p["id"], p.get("fortune")) for p in v12["places"]][:3])
    first_id = v12["places"][0]["id"]
    d0 = towns_book.place_view(conn, pid, first_id)
    check("T12: with no stamp, the drill-in's fortune is null",
          d0 is not None and "fortune" in d0 and d0["fortune"] is None, (d0 or {}).get("fortune"))
    stamp = {"state": "HOLDING", "reasons": ["lean", "quiet", "purse", "trade_road"], "day": 700123}
    b = _blob_of(first_id)
    b["fortune"] = dict(stamp)
    _set_blob(first_id, b)
    v12b = towns_book.view(conn, pid)
    got = next((p.get("fortune") for p in v12b["places"] if p["id"] == first_id), "missing")
    check("T12: a stamped place carries its state, reasons and day as stamped", got == stamp, got)
    check("T12: the other places stay null",
          all(p["fortune"] is None for p in v12b["places"] if p["id"] != first_id))
    d1 = towns_book.place_view(conn, pid, first_id)
    check("T12: the drill-in carries the same fortune", (d1 or {}).get("fortune") == stamp, (d1 or {}).get("fortune"))
    b = _blob_of(first_id)
    b["fortune"] = {"state": "PROSPEROUS", "reasons": ["fed"], "day": 1}
    _set_blob(first_id, b)
    got = next((p.get("fortune") for p in towns_book.view(conn, pid)["places"] if p["id"] == first_id), "missing")
    check("T12: a state town_growth never writes is not shown", got is None, got)
    b = _blob_of(first_id)
    b["fortune"] = {"state": "FAILING", "reasons": ["hungry", None, 3, ""], "day": "x"}
    _set_blob(first_id, b)
    got = next((p.get("fortune") for p in towns_book.view(conn, pid)["places"] if p["id"] == first_id), "missing")
    check("T12: only string reason keys cross; a bad day reads 0",
          got == {"state": "FAILING", "reasons": ["hungry"], "day": 0}, got)


def main():
    print("=== towns book probe ===")
    if not os.environ.get("SOVEREIGN_PROBE_WORK_DIR") or not os.environ.get("SOVEREIGN_WORLD_DIR"):
        print("REFUSED: run through backend/db/run_probes.py (it hands this probe a world copy)")
        sys.exit(2)
    db_dir = world_paths.db_file()
    db = kuzu.Database(db_dir)
    conn = kuzu.Connection(db)
    try:
        run_probe(conn)
    finally:
        del conn
        db.close()
    print(f"\n=== {PASS} passed, {FAIL} failed ===")
    sys.exit(0 if FAIL == 0 else 1)


if __name__ == "__main__":
    main()
