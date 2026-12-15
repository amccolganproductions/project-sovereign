"""
render_digest_probe.py - THE STEWARD'S RENDER-DAY LETTER WHEN THE LORD IS AWAY (Towns B11).

Run through the runner (it hands this probe a pristine world copy):
    backend/.venv/Scripts/python.exe backend/db/run_probes.py --probe render_digest_probe

Checks (each on its own account day):
  RG1. away all day: exactly ONE officer_digest letter from the steward, routed to the town the
       lord is in (not his seat), carrying every head's name and what he brought, and the robbery;
       nothing is sent before the hall's close (07:30, 12:00, 16:59);
  RG2. the 08:00 robbery word is folded in: delivered, carried by the letter (word_events), and the
       robbery's fact is said exactly once in the letter; more ticks, a reload (memo reset) and a
       late tick never make a second letter;
  RG3. heard in the morning (in the keep at 09:00) then rode out: no letter at 17:00;
  RG4. home all day: no letter; and the morning word is left open for the steward to tell him;
  RG5. a long stride across the whole day (07:00 -> 18:00, hall never opened): an absent lord
       still gets his one letter; a present lord (in the keep at the close) none;
  RG6. an ordinary day makes no letter and writes no state;
  RG7. the letter's facts carry no "seen" figures of a lord who was not there (no per-town
       share/robbed split beyond what reached the chest) and no toast machinery is touched.
"""
import datetime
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
from db import finance_engine as fe  # noqa: E402
from db import justice_engine as je  # noqa: E402
from db import moot_session as ms  # noqa: E402
from db import post_engine as pe  # noqa: E402
from db import reeves  # noqa: E402
from db import render_day  # noqa: E402
from db import render_ride  # noqa: E402
from db import schema  # noqa: E402
from db import word  # noqa: E402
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


def _rows(conn, q, p=None):
    res = conn.execute(q, p or {})
    out = []
    while res.has_next():
        out.append(res.get_next())
    return out


def _digests(conn, pid):
    return sorted((l for l in pe.all_letters(conn)
                   if (l.get("draft") or {}).get("purpose") == "officer_digest"
                   and (l.get("draft") or {}).get("office") == "steward"
                   and l.get("recipient_cid") == pid
                   and any("render day" in str(f) for f in (l.get("draft") or {}).get("facts") or [])),
                  key=lambda l: l["id"])


def run_probe(conn):
    schema.ensure_migrations(conn)
    fe.ensure_schema(conn)
    je.ensure_schema(conn)
    reeves.ensure_reeves(conn)

    pid = ms._player_id(conn)
    fort_id = word.seat_of(conn, pid) if pid else None
    hall_pair = ms.moot_room(conn, fort_id) if fort_id else None
    hall = hall_pair[0] if hall_pair else None
    county = render_ride.seat_county(conn, pid) if pid else ""
    if not county and fort_id:
        county = je.county_of(conn, fort_id)
    place_rows = []
    if county:
        place_rows = _rows(conn, "MATCH (co:LocationNode {id: $c})-[:CONTAINS]->(s:LocationNode) "
                                 "WHERE s.type IN ['Settlement', 'Village'] RETURN s.id, s.name ORDER BY s.id",
                           {"c": county})
    if len(place_rows) < 2:
        place_rows = _rows(conn, "MATCH (s:LocationNode) WHERE s.type IN ['Settlement', 'Village'] "
                                 "RETURN s.id, s.name ORDER BY s.id")
    cast = []
    for sid, sname in place_rows[:3]:
        cid = reeves.reeve_of(conn, sid, create=True)
        if cid:
            cast.append((sid, sname or sid, reeves.style_of(conn, sid), cid))
    steward = word.steward_of(conn, fort_id) if fort_id else None
    from db import bearer
    picked = bearer.pick_bearer(conn, pid, "steward") if pid else None
    if not (pid and fort_id and hall and len(cast) >= 2 and picked):
        check("RG0: world has player, seat, hall, >= 2 reeves and someone to write",
              False, f"pid={pid} fort={fort_id} hall={hall} cast={cast} picked={picked}")
        return
    town = cast[0][0]                      # where the lord is when away: not his seat
    head_names = {cid: ms._names(conn, [cid]).get(cid, "") for _s, _n, _st, cid in cast}

    real_lord_place = word.lord_place
    real_no_llm = pe.no_llm
    pe.no_llm = lambda: False              # keep the mint's draft (the facts) readable
    word.lord_place = lambda c, p, locations=None: town

    def set_day(day, robbed=True):
        mkey = f"probe-{day}"
        fstate = fe._load_state(conn)
        towns = {}
        for i, (sid, sname, style, cid) in enumerate(cast):
            rob = 120 if (robbed and i == 0) else 0
            towns[sid] = {"name": sname, "style": style, "head": cid, "share_d": 360,
                          "robbed_d": rob, "skim_d": 0, "delivered_d": 360 - rob, "outlaw": ""}
        fstate["render_rides"] = {"mkey": mkey, "county": county or "county_probe",
                                  "day": int(day), "towns": towns}
        fe._save_state(conn, fstate)
        jstate = je._load_state(conn)
        jstate.pop(render_day.RENDER_DAY_KEY, None)
        jstate.pop(render_day.DIGEST_KEY, None)
        je._save_state(conn, jstate)
        render_day.reset_memo()
        ev = None
        if robbed:
            t0 = towns[cast[0][0]]
            ev = word.send_word(
                conn, facts=[f"{word.tok(cast[0][3])}, {t0['style'].lower()} of {t0['name']}, was robbed "
                             f"on the road to the keep with the month's render: ROBBERYMARK of it was taken."],
                subjects=[cast[0][3]], origin_id=fort_id, scope=word.HOUSEHOLD,
                kind="render_robbed", bearer=steward, at_minute=day * 1440 + 8 * 60,
                until=(day + 10) * 1440)
        return ev

    def at(day, h, m=0):
        return day * 1440 + h * 60 + m

    def day_of(y, mo):
        return datetime.date(y, mo, 1).toordinal()

    try:
        # ---------------------------------------------------------------- RG1 / RG2: away all day
        print("\nRG1/RG2. away all day")
        d1 = day_of(1066, 2)
        ev1 = set_day(d1)
        loc = {pid: town}
        before = {l["id"] for l in _digests(conn, pid)}
        for h, m in ((7, 30), (8, 5), (12, 0), (16, 59)):
            render_day.on_tick(conn, at(d1, h, m), loc)
        mid = {l["id"] for l in _digests(conn, pid)} - before
        check("RG1: nothing is sent before the hall's close (07:30, 08:05, 12:00, 16:59)", not mid, str(mid))
        render_day.on_tick(conn, at(d1, 17, 0), loc)
        got = [l for l in _digests(conn, pid) if l["id"] not in before]
        check("RG1: exactly one steward digest at 17:00", len(got) == 1, f"n={len(got)}")
        letter = got[0] if got else {}
        facts = (letter.get("draft") or {}).get("facts") or []
        blob = " ".join(str(f) for f in facts)
        check("RG1: it is from the steward, to the lord, and routed to the town he is in, not the seat",
              letter.get("sender_cid") == picked[0] and letter.get("to_place") == town
              and town != fort_id and (letter.get("draft") or {}).get("office") == picked[1],
              f"sender={letter.get('sender_cid')} to={letter.get('to_place')} town={town} seat={fort_id}")
        check("RG1: it names every head and says what he brought",
              all(head_names[c] and head_names[c] in blob for _s, _n, _st, c in cast)
              and all(n in blob for _s, n, _st, _c in cast),
              blob[:400])
        check("RG1: it says the robbery",
              "ROBBERYMARK" in blob and blob.count("ROBBERYMARK") == 1, blob[:400])
        check("RG2: the robbery word is folded in and delivered, carried by the letter",
              ev1 in (letter.get("word_events") or [])
              and ((word._load(conn, ev1) or {}).get("word") or {}).get("state") == "delivered",
              f"ev={ev1} we={letter.get('word_events')}")
        for h, m in ((17, 30), (18, 0), (21, 0)):
            render_day.on_tick(conn, at(d1, h, m), loc)
        render_day.reset_memo()                                  # a reload
        render_day.on_tick(conn, at(d1, 22, 0), loc)
        again = [l for l in _digests(conn, pid) if l["id"] not in before]
        check("RG2: later ticks and a reload make no second letter (robbery reported once in total)",
              len(again) == 1, f"n={len(again)}")
        check("RG7: the letter carries no lord's-eye figure (no 'seen' split of share and robbery)",
              "share" not in blob.lower() and "seen" not in blob.lower(), blob[:300])

        # ---------------------------------------------------------------- RG3: heard then rode out
        print("\nRG3. heard in the morning, then rode out")
        d3 = day_of(1066, 3)
        set_day(d3)
        loc = {pid: hall}
        before = {l["id"] for l in _digests(conn, pid)}
        render_day.on_tick(conn, at(d3, 9, 0), loc)
        loc[pid] = town
        for h in (12, 16, 17, 18):
            render_day.on_tick(conn, at(d3, h, 0), loc)
        check("RG3: in the keep at 09:00 then gone by the close: no letter",
              not ({l["id"] for l in _digests(conn, pid)} - before))
        check("RG3: the heard flag is on the day's state",
              (je._load_state(conn).get(render_day.DIGEST_KEY) or {}).get("heard") is True)

        # ---------------------------------------------------------------- RG4: home all day
        print("\nRG4. home all day")
        d4 = day_of(1066, 4)
        ev4 = set_day(d4)
        loc = {pid: hall}
        before = {l["id"] for l in _digests(conn, pid)}
        for h in (8, 10, 13, 16, 17, 19):
            render_day.on_tick(conn, at(d4, h, 0), loc)
        check("RG4: home: no letter",
              not ({l["id"] for l in _digests(conn, pid)} - before))
        st4 = ((word._load(conn, ev4) or {}).get("word") or {}).get("state")
        check("RG4: the morning word is NOT folded away (he is told it himself)",
              st4 in ("pending", "carrying", "delivered") and st4 != "lapsed" and
              not ((word._load(conn, ev4) or {}).get("word") or {}).get("by") == "steward_digest",
              str(st4))

        # ---------------------------------------------------------------- RG5: a long stride
        print("\nRG5. one stride across the whole day")
        d5 = day_of(1066, 5)
        set_day(d5)
        loc = {pid: town}
        before = {l["id"] for l in _digests(conn, pid)}
        render_day.on_tick(conn, at(d5, 7, 0), loc)
        render_day.on_tick(conn, at(d5, 18, 0), loc)
        check("RG5: hall never opened, tick jumps past the close, lord away: one letter",
              len({l["id"] for l in _digests(conn, pid)} - before) == 1)
        d5b = day_of(1066, 6)
        set_day(d5b)
        loc = {pid: hall}
        before = {l["id"] for l in _digests(conn, pid)}
        render_day.on_tick(conn, at(d5b, 7, 0), loc)
        render_day.on_tick(conn, at(d5b, 18, 0), loc)
        check("RG5: same stride, lord standing in the keep at the close: no letter",
              not ({l["id"] for l in _digests(conn, pid)} - before))

        # ---------------------------------------------------------------- RG8: the clock reaches 17:00 before the month is struck
        print("\nRG8. the month not yet struck when the clock crosses into the 1st after 17:00")
        d8 = day_of(1066, 8)
        set_day(d8, robbed=False)
        fs8 = fe._load_state(conn)
        rides8 = fs8.pop("render_rides")
        fe._save_state(conn, fs8)
        render_day.reset_memo()
        loc = {pid: town}
        before = {l["id"] for l in _digests(conn, pid)}
        for h, m in ((17, 0), (17, 30)):
            render_day.on_tick(conn, at(d8, h, m), loc)
        check("RG8: no ride on the record yet: no letter, and the day is NOT latched as settled",
              not ({l["id"] for l in _digests(conn, pid)} - before)
              and not (je._load_state(conn).get(render_day.DIGEST_KEY) or {}).get("sent"),
              str(je._load_state(conn).get(render_day.DIGEST_KEY)))
        fs8 = fe._load_state(conn)
        fs8["render_rides"] = rides8                  # the day pass strikes the month ...
        fe._save_state(conn, fs8)
        render_day.reset_memo()                       # ... and asks render day again (finance_engine)
        for h in (18, 19, 21):
            render_day.on_tick(conn, at(d8, h, 0), loc)
        check("RG8: once the month is struck the steward's letter goes, exactly one",
              len({l["id"] for l in _digests(conn, pid)} - before) == 1,
              f"n={len({l['id'] for l in _digests(conn, pid)} - before)}")

        # ---------------------------------------------------------------- RG9: a stride out of the 1st
        print("\nRG9. one stride from the 1st's afternoon into the 2nd (a night at an inn)")
        d9 = day_of(1066, 9)
        set_day(d9)
        loc = {pid: town}
        before = {l["id"] for l in _digests(conn, pid)}
        render_day.on_tick(conn, at(d9, 14, 0), loc)
        render_day.on_tick(conn, at(d9 + 1, 2, 0), loc)
        render_day.on_tick(conn, at(d9 + 1, 9, 0), loc)
        render_day.on_tick(conn, at(d9 + 2, 9, 0), loc)
        check("RG9: the 1st's letter is sent on the 2nd, once, and not again on the 3rd",
              len({l["id"] for l in _digests(conn, pid)} - before) == 1,
              f"n={len({l['id'] for l in _digests(conn, pid)} - before)}")

        # ---------------------------------------------------------------- RG6: ordinary day
        print("\nRG6. an ordinary day")
        d6 = day_of(1066, 7) + 3
        render_day.reset_memo()
        jstate = je._load_state(conn)
        jstate.pop(render_day.DIGEST_KEY, None)
        je._save_state(conn, jstate)
        before = {l["id"] for l in _digests(conn, pid)}
        for h in (8, 12, 17, 20):
            render_day.on_tick(conn, at(d6, h, 0), {pid: town})
        check("RG6: no letter and no state on an ordinary day",
              not ({l["id"] for l in _digests(conn, pid)} - before)
              and render_day.DIGEST_KEY not in je._load_state(conn))
    finally:
        word.lord_place = real_lord_place
        pe.no_llm = real_no_llm
        render_day.reset_memo()


def main():
    print("=== render_digest probe ===")
    db = kuzu.Database(world_paths.db_file())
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
