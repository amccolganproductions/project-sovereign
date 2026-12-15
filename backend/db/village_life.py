"""village_life.py - THE VILLAGE GREEN AND THE MANOR COURT (Living Towns P8, 2026-11-12).

Plan section 18, P8: "The same at both ends of the scale: the village green and manor court."
Everything the town got tonight was built for towns; a village had the reeve, a weaver and the day
of rest. This module is what a village adds:

THE GREEN. Every village has a green: the open ground nearest its middle (street_crowd.StreetPlan.
green: a pure function of the layout, so every old world has one and nothing is stored). Village
life gathers there instead of on the roads: the evening air, the after-office talk on a day of
rest, the ale of a feast, the market, a performer's spot, the procession's end, the children at
play by day (PLAY_ACT: a village child of CHILD_FROM..CHILD_TO years, on a keyed die, in the
hours before and after dinner), and the MANOR COURT. The street places them (StreetPlan.place:
`GREEN_ACTS`), the life endpoint reports the green and turns the court's ring to the reeve
(dress_street).

THE MANOR COURT (the hallmote). Each village of the lord's SEAT county holds its own court once a
month on a fixed day of the month (court_date: keyed by the village, moved a day past a day its
faith keeps), at 10:00 for two hours, on the green (a village raises no manor hall of its own:
manors are the county's structures). The reeve presides. The DOCKET is drawn from the village's
own people the morning of the sitting (draw_docket): a petty wrong the wronged soul knows of (the
petitions machinery's redress source), debts between villagers (the OWES_DEBT edges), and the
neighbours' quarrels of a village (a boundary, a stray beast), at most DOCKET_MAX. It is held
by rule when the lord is away: the reeve decides (rule_matter), money moves only through
purse.transfer to a real payee (the winner, or the reeve for the court's time), and a debtor or
neighbour who cannot pay owes it (justice_engine._owe: the next court hears it). A petty wrong
whose doer cannot pay the bot is set in the STOCKS on the green (public_justice's spectacle: the
same crowd, the same deed). Each ruling is the PUBLIC deed `hallmote_ruling` (the presider its
actor, the loser its victim); the witnesses are the written souls who were there (the parties,
the watchers the schedule drew, the souls on the green, the lord) and judge the presider by
their own values (virtues.judge through deeds.learn).

WHEN THE LORD IS THERE, he may preside: while a sitting is open and he stands on the village's
ground (his LIVE location, checked on the server again at the answer) each matter is a card in
his docket (matters._adapt_village_court) with two verbs; what he does not answer by the close
the reeve rules, as ever. The castle moot (moot_session) is untouched.

STORE: an EventNode per sitting (type 'hallmote', id ev_hm_<village>_<day>; state scheduled ->
sitting -> occurred | stale; abs_minute the opening; detail JSON the docket and the result).
Nothing else; no column. The CALENDAR line "The manor court at <village>" is a pure function of the
date (calendar_entries), a custom of the lord's own county, always shown.

Nothing here speaks for anyone: every line is fixed narration of facts; the villagers' words in
the talk are the model's.
"""
import datetime
import json
import math
import zlib

EVENT_TYPE = "hallmote"
COURT_HOUR = 10
COURT_MIN = 120                 # the court sits two hours
GATHER_MIN = 15                 # the cast stands on the green this long before the hour
LEAVE_MIN = 15                  # ...and lingers this long after
WATCH_SHARE = 0.25              # the share of the village (each soul's own die) that comes to watch
DOCKET_MAX = 3
DEBTS_MAX = 2
NEIGHBOUR_MAX = 2
RESIDENTS_CAP = 400

# money of the small matters (silver pence)
AMENDS = {"boundary": 6, "stray": 4}        # the loser of a neighbours' quarrel pays the other
COURT_FEE = 2                               # a claim dismissed costs its maker this, to the reeve
PETTY_CRIMES = ("trespass", "theft")        # a wrong the manor court hears (justice_model.CRIMES)
PETTY_SEVERITY_MAX = 3
STOCKS_MIN = 240                            # a petty wrong unpaid sits in the stocks this long
DEED_KIND = "hallmote_ruling"
DEED_SEVERITY = 2

# the children's play (a schedule activity: the green by day)
CHILD_FROM, CHILD_TO = 5, 13                # years: not a babe in arms, not a youth at the plough
PLAY_P = 0.55
PLAY_HOURS = (9, 10, 11, 14, 15, 16, 17)

# PROMPT TEXT - orchestrator owns wording: the schedule's activity lines (the dialogue prompt states
# a soul's activity to whoever talks to her).
ACT_PLAY = "Playing on the green"
ACT_COURT_REEVE = "Holding the manor court"
ACT_COURT_PARTY = "Before the manor court"
ACT_COURT_WATCH = "At the manor court"
COURT_ACTS = frozenset({ACT_COURT_REEVE, ACT_COURT_PARTY, ACT_COURT_WATCH})
ACT_EVENING = "Taking the evening air"      # schedule_model's own line: on a village's green

# What a village's street places on the GREEN (StreetPlan.place). The town acts that name the square
# (the market, the ale, the performers, the procession's end) stand on the green in a village.
GREEN_ACTS = frozenset({ACT_PLAY, ACT_EVENING}) | COURT_ACTS

CARD_VERBS = ("hm_for", "hm_against", "hm_pay", "hm_respite")


def _h(s):
    return zlib.crc32(str(s).encode("utf-8"))


def _h01(s):
    return (_h(s) % 100_000) / 100_000.0


def _rows(conn, q, p=None):
    res = conn.execute(q, p or {})
    out = []
    while res.has_next():
        out.append(res.get_next())
    return out


def _one(conn, q, p=None):
    rows = _rows(conn, q, p)
    return rows[0] if rows else None


def _jload(s):
    try:
        d = json.loads(s or "{}")
    except (TypeError, ValueError):
        d = {}
    return d if isinstance(d, dict) else {}


def _ord(day):
    try:
        return day.toordinal()
    except Exception:
        return None


_COURT_DATES = {}          # (village id, year, month) -> date
_SITTING = {}              # (village id, day ordinal) -> sitting dict | None
_EPOCH = {"n": 0}
_LIVE = {"ord": None, "stamp": -1, "ids": []}


def reset_memo():
    _COURT_DATES.clear()
    _SITTING.clear()
    _LIVE.update({"ord": None, "stamp": -1, "ids": []})


def bump():
    """A sitting was made, opened or closed: what the schedule remembers of today is stale."""
    _EPOCH["n"] += 1
    _SITTING.clear()
    _LIVE.update({"ord": None, "stamp": -1, "ids": []})


# ---------------------------------------------------------------------------
# when: the court's day
# ---------------------------------------------------------------------------

def _keeps_day(conn, vid, d):
    """Does the village's faith keep this date as a rest day, an office day or a feast?"""
    try:
        from db import holy_day
        if holy_day.is_new_year(d):
            return True
        if not holy_day.any_day_on(d):
            return False
        rid = holy_day.place_faith(conn, vid)
        day = holy_day.day_of(rid, d)
        return bool(day and not day["secret"])
    except Exception:
        return False


def court_date(conn, vid, year, month):
    """The date the village's manor court sits in this month: a fixed day of the month keyed by the
    village (the 1st..27th), moved a day later for each day its faith keeps (never into the next
    month)."""
    key = (vid, int(year), int(month))
    got = _COURT_DATES.get(key)
    if got is not None:
        return got
    base = 1 + _h(f"hallmote|{vid}") % 27
    d = datetime.date(int(year), int(month), base)
    for _k in range(3):
        if _keeps_day(conn, vid, d):
            d = d + datetime.timedelta(days=1)
        else:
            break
    if len(_COURT_DATES) > 800:
        _COURT_DATES.clear()
    _COURT_DATES[key] = d
    return d


def is_court_day(conn, vid, d):
    try:
        return court_date(conn, vid, d.year, d.month) == d
    except Exception:
        return False


def sitting_id(vid, day_ord):
    return f"ev_hm_{vid}_{int(day_ord)}"


def window(start):
    """(gather_from, open, close, leave_by) in game minutes for a sitting opening at `start`."""
    start = int(start)
    return start - GATHER_MIN, start, start + COURT_MIN, start + COURT_MIN + LEAVE_MIN


# ---------------------------------------------------------------------------
# the store: a sitting is an EventNode
# ---------------------------------------------------------------------------

def _sitting_of(row):
    ev_id, state, absm, dur, room, rname, det = row
    d = _jload(det)
    return {"id": ev_id, "state": state, "start": int(absm or 0), "village": room or d.get("village") or "",
            "village_name": rname or "", "detail": d, "reeve": d.get("reeve") or "",
            "matters": list(d.get("matters") or []), "county": d.get("county") or ""}


_Q = ("MATCH (e:EventNode) WHERE e.type = 'hallmote' AND e.abs_minute >= $lo AND e.abs_minute <= $hi "
      "RETURN e.id, e.state, e.abs_minute, e.duration_min, e.room_id, e.room_name, e.detail "
      "ORDER BY e.abs_minute, e.id")


def get(conn, ev_id):
    row = _one(conn, "MATCH (e:EventNode {id: $id}) RETURN e.id, e.state, e.abs_minute, e.duration_min, "
                     "e.room_id, e.room_name, e.detail", {"id": ev_id})
    return _sitting_of(row) if row else None


def sittings_between(conn, lo, hi):
    return [_sitting_of(r) for r in _rows(conn, _Q, {"lo": int(lo), "hi": int(hi)})]


def sitting_on(conn, vid, g_date):
    """The village's sitting on this date (any state) or None; memoised until the next bump."""
    o = _ord(g_date)
    if o is None or not vid:
        return None
    key = (vid, o)
    if key in _SITTING:
        return _SITTING[key]
    got = get(conn, sitting_id(vid, o))
    if len(_SITTING) > 400:
        _SITTING.clear()
    _SITTING[key] = got
    return got


def _save(conn, ev, state=None, **det):
    d = dict(ev["detail"])
    d.update(det)
    d["matters"] = ev["matters"]
    if state:
        conn.execute("MATCH (e:EventNode {id: $id}) SET e.state = $s, e.detail = $d",
                     {"id": ev["id"], "s": state, "d": json.dumps(d)})
        ev["state"] = state
    else:
        conn.execute("MATCH (e:EventNode {id: $id}) SET e.detail = $d", {"id": ev["id"], "d": json.dumps(d)})
    ev["detail"] = d
    bump()


def _make_node(conn, ev_id, vid, vname, reeve, day_ord, county, matters):
    start = int(day_ord) * 1440 + COURT_HOUR * 60
    detail = {"village": vid, "village_name": vname, "reeve": reeve or "", "county": county or "",
              "matters": matters, "presided": "", "witnesses": [], "lord_present": False}
    conn.execute(
        "CREATE (e:EventNode {id: $id, description: $descr, "
        "type: 'hallmote', fort_id: '', room_id: $room, room_name: $rn, "
        "subject_id: $subj, target_id: '', thread_id: '', "
        "template_key: 'hallmote', state: 'scheduled', juiciness: 1, "
        "is_public: false, abs_minute: $abs, duration_min: $dur, "
        "created_date: $day, rumor_t0: 0, detail: $detail})",
        {"id": ev_id, "descr": f"The manor court sits at {vname or 'the village'}.",
         "room": vid, "rn": vname or "", "subj": reeve or "", "abs": start, "dur": COURT_MIN,
         "day": datetime.date.fromordinal(max(1, int(day_ord))), "detail": json.dumps(detail)})
    return start


# ---------------------------------------------------------------------------
# the village's people
# ---------------------------------------------------------------------------

def _residents(conn, vid, g_date):
    """[cid] of the village's living adult ordinary people (not the reeve, clergy, nobles, the
    fighting men), id order: town_fair's own reading of a place's people."""
    from db import town_fair
    return [cid for cid, _g in town_fair._residents(conn, vid, g_date)][:RESIDENTS_CAP]


def _name(conn, cid):
    r = _one(conn, "MATCH (c:Character {id: $c}) RETURN c.name", {"c": cid})
    return (r[0] if r and r[0] else "") or "a villager"


def _alive(conn, cid):
    r = _one(conn, "MATCH (c:Character {id: $c}) RETURN coalesce(c.is_dead, false)", {"c": cid})
    return bool(r) and not r[0]


def _gold(conn, cid):
    r = _one(conn, "MATCH (c:Character {id: $c}) RETURN coalesce(c.gold, 0)", {"c": cid})
    return int(r[0]) if r else 0


def _village_of_home(conn, cid):
    """The village a soul is anchored in (her house's village, or the village node itself)."""
    r = _one(conn, "MATCH (c:Character {id: $c})-[:LOCATED_IN]->(l:LocationNode) RETURN l.id, l.type", {"c": cid})
    if not r:
        return ""
    if r[1] == "Village":
        return r[0]
    up = _one(conn, "MATCH (v:LocationNode)-[:CONTAINS]->(l:LocationNode {id: $l}) "
                    "WHERE v.type = 'Village' RETURN v.id ORDER BY v.id", {"l": r[0]})
    return up[0] if up else ""


# ---------------------------------------------------------------------------
# the docket
# ---------------------------------------------------------------------------

def _matter(i, kind, claimant, respondent, **kw):
    m = {"i": i, "kind": kind, "claimant": claimant, "respondent": respondent, "state": "open",
         "ruling": "", "by": "", "pence": 0, "paid": 0, "ref": "", "crime": "", "stocks": False,
         "owes": 0}
    m.update(kw)
    return m


def draw_docket(conn, vid, day_ord, pid=None):
    """The matters before the court on `day_ord` (a list of dicts, at most DOCKET_MAX), read from
    the village's people NOW: a petty wrong, then the debts between villagers, then the neighbours'
    quarrels (keyed by the village and the day). Reads only."""
    g_date = datetime.date.fromordinal(max(1, int(day_ord)))
    res = _residents(conn, vid, g_date)
    out = []
    if len(res) < 2:
        return out
    resset = set(res)
    # 1. a petty wrong the wronged soul knows of (petitions' redress source), doer and victim both
    #    of the village: never the lord's own deed
    try:
        from db import petitions
        from db import justice_model as jm
        wronged = petitions._redress_for(conn, pid or "", res, int(day_ord))
        for victim in sorted(wronged):
            did, doer, crime = wronged[victim]
            if doer not in resset or crime not in PETTY_CRIMES:
                continue
            spec = jm.CRIMES.get(crime) or {}
            if int(spec.get("severity") or 9) > PETTY_SEVERITY_MAX:
                continue
            out.append(_matter(len(out), "wrong", victim, doer, ref=did, crime=crime,
                               pence=int(spec.get("bot") or 24)))
            break
    except Exception as exc:
        print(f"[village-life] the wrongs of {vid} unread: {exc}")
    # 2. debts between villagers (an installment debt struck by a doom, a bot, a wite; never a loan)
    try:
        n = 0
        for a, b, case_id, pence, kind in _rows(
                conn, "MATCH (a:Character)-[r:OWES_DEBT]->(b:Character) "
                      "WHERE a.id IN $ids AND b.id IN $ids AND r.pence > 0 "
                      "RETURN a.id, b.id, r.case_id, r.pence, coalesce(r.kind, '') ORDER BY a.id, b.id, r.case_id",
                {"ids": res}):
            if str(kind).startswith("loan:") or len(out) >= DOCKET_MAX or n >= DEBTS_MAX:
                continue
            out.append(_matter(len(out), "debt", b, a, ref=case_id, pence=int(pence)))
            n += 1
    except Exception as exc:
        print(f"[village-life] the debts of {vid} unread: {exc}")
    # 3. neighbours' quarrels, keyed by the village and the day
    taken = {m["claimant"] for m in out} | {m["respondent"] for m in out}
    pool = [c for c in res if c not in taken]
    n = 0
    for slot in range(NEIGHBOUR_MAX):
        if len(out) >= DOCKET_MAX or len(pool) < 2:
            break
        if _h01(f"hallmote|{vid}|{day_ord}|quarrel{slot}") >= (0.85 if slot == 0 else 0.45):
            continue
        a = pool[_h(f"hallmote|{vid}|{day_ord}|a{slot}") % len(pool)]
        pool.remove(a)
        b = pool[_h(f"hallmote|{vid}|{day_ord}|b{slot}") % len(pool)]
        pool.remove(b)
        kind = "boundary" if _h01(f"hallmote|{vid}|{day_ord}|kind{slot}") < 0.5 else "stray"
        out.append(_matter(len(out), kind, a, b, pence=AMENDS[kind]))
        n += 1
    return out


# ---------------------------------------------------------------------------
# the day pass and the clock
# ---------------------------------------------------------------------------

def courts_places(conn, pid):
    """[(village id, name)] of the villages of every county the lord directly holds
    (Count-tier titles, falling back to the seat county), in id order (OI-884)."""
    if not pid:
        return []
    counties = set()
    try:
        from db import punishments as pun
        counties.update(pun.held_counties(conn, pid))
    except Exception:
        pass
    if not counties:
        try:
            from db import reeve_choosing
            return [(sid, nm) for sid, nm, t in reeve_choosing.places(conn, pid) if t == "Village"]
        except Exception:
            return []
    rows = _rows(
        conn,
        "MATCH (co:LocationNode)-[:CONTAINS]->(v:LocationNode) "
        "WHERE co.id IN $c AND v.type = 'Village' "
        "RETURN DISTINCT v.id, v.name ORDER BY v.id",
        {"c": sorted(counties)})
    return [(r[0], r[1] or "") for r in rows if r[0]]


def _county_of(conn, vid):
    r = _one(conn, "MATCH (co:LocationNode)-[:CONTAINS]->(v:LocationNode {id: $v}) WHERE co.type = 'County' "
                   "RETURN co.id ORDER BY co.id", {"v": vid})
    return r[0] if r else ""


def ensure_sitting(conn, vid, vname, day_ord, pid=None):
    """The village's sitting on `day_ord`, made once (the node's id is the thing's own) with its
    docket drawn. -> the sitting dict, or None when the village has no reeve to sit."""
    ev_id = sitting_id(vid, day_ord)
    have = get(conn, ev_id)
    if have:
        return have
    reeve = None
    try:
        from db import reeves
        reeve = reeves.reeve_of(conn, vid, create=False)
    except Exception as exc:
        print(f"[village-life] reeve of {vid} unread: {exc}")
    matters = draw_docket(conn, vid, day_ord, pid) if reeve else []
    start = _make_node(conn, ev_id, vid, vname, reeve, day_ord, _county_of(conn, vid), matters)
    if not reeve:
        conn.execute("MATCH (e:EventNode {id: $id}) SET e.state = 'stale'", {"id": ev_id})
    bump()
    return get(conn, ev_id)


def daily_pass(conn, day_ord, events=None):
    """The day pass (tick_engine._run_day_passes_impl; the Span runs the same one): on a village's
    court day the sitting is made, and every sitting a day behind us is closed by the reeve's rule.
    Idempotent. -> sittings made."""
    day_ord = int(day_ord)
    made = 0
    try:
        from db import matters as _mt
        pid = _mt.player_id(conn)
    except Exception:
        pid = None
    if pid:
        d = datetime.date.fromordinal(max(1, day_ord))
        for vid, vname in courts_places(conn, pid):
            try:
                if is_court_day(conn, vid, d) and not get(conn, sitting_id(vid, day_ord)):
                    if ensure_sitting(conn, vid, vname, day_ord, pid):
                        made += 1
            except Exception as exc:
                print(f"[village-life] sitting at {vid} skipped: {exc}")
    # anything unfinished from before today is finished now, by rule
    try:
        for ev in sittings_between(conn, (day_ord - 40) * 1440, day_ord * 1440 - 1):
            if ev["state"] in ("scheduled", "sitting"):
                close_sitting(conn, ev, ev["start"] + COURT_MIN, locations=None)
    except Exception as exc:
        print(f"[village-life] stale sittings not closed: {exc}")
    return made


def on_tick(conn, now_abs, locations=None):
    """The per-tick hook (tick_engine, beside punishments.on_tick): open today's sittings at their
    hour, close them at the close. Cheap: one read of today's sittings every few game minutes."""
    now_abs = int(now_abs)
    day = now_abs // 1440
    if _LIVE["ord"] != day or now_abs // 5 != _LIVE["stamp"]:
        ids = [(ev["id"]) for ev in sittings_between(conn, day * 1440, day * 1440 + 1439)
               if ev["state"] in ("scheduled", "sitting")]
        _LIVE.update({"ord": day, "stamp": now_abs // 5, "ids": ids})
    done = []
    for ev_id in list(_LIVE["ids"]):
        ev = get(conn, ev_id)
        if not ev or ev["state"] not in ("scheduled", "sitting"):
            continue
        lo, op, cl, _lv = window(ev["start"])
        if now_abs >= cl:
            close_sitting(conn, ev, now_abs, locations)
            done.append(ev_id)
        elif now_abs >= op and ev["state"] == "scheduled":
            _save(conn, ev, "sitting")
    return done


# ---------------------------------------------------------------------------
# presence and witnesses
# ---------------------------------------------------------------------------

def _locations():
    try:
        import move_engine
        return move_engine._get_locations()
    except Exception:
        return {}


def lord_on_ground(conn, vid, locations=None, live=True):
    """(player id, True) when the lord's LIVE location is on this village's ground (the green, a
    street, a house) - the one test the server makes again at the answer. `live` False with no
    map given: nobody is placed (a catch-up has no street)."""
    try:
        import move_engine
        from db import matters as _mt
        pid = _mt.player_id(conn)
        if locations is None and not live:
            return pid, False
        locs = locations if locations is not None else _locations()
        loc = (locs or {}).get(pid)
        if pid and loc and (loc == vid or move_engine.on_grounds(loc, vid)
                            or vid in move_engine.ancestry(loc)):
            return pid, True
        return pid, False
    except Exception:
        return None, False


def watchers(conn, ev, cids):
    """The souls of `cids` whose own die sends them to watch this sitting."""
    return [c for c in cids if _h01(f"{c}|{ev['id']}|watch") < WATCH_SHARE]


def _witnesses(conn, ev, locations):
    """(written witnesses, lord id or None): the reeve, the parties, the watchers the schedule drew
    and whoever stands on the village's ground in the live map."""
    vid = ev["village"]
    g_date = datetime.date.fromordinal(max(1, ev["start"] // 1440))
    res = _residents(conn, vid, g_date)
    cast = {ev["reeve"]} if ev["reeve"] else set()
    for m in ev["matters"]:
        cast.add(m["claimant"])
        cast.add(m["respondent"])
    cast |= set(watchers(conn, ev, res))
    pid, here = lord_on_ground(conn, vid, locations, live=False)
    live = set()
    if isinstance(locations, dict):
        try:
            import move_engine
            for cid, loc in list(locations.items()):
                if cid != pid and loc and (loc == vid or move_engine.on_grounds(loc, vid)):
                    live.add(cid)
        except Exception:
            pass
    cast |= live
    cast.discard(pid)
    written = set()
    if cast:
        written = {r[0] for r in _rows(
            conn, "MATCH (c:Character) WHERE c.id IN $ids AND coalesce(c.is_dead, false) = false "
                  "AND coalesce(c.is_placeholder, false) = false RETURN c.id", {"ids": sorted(cast)})}
    return sorted(written), (pid if here else None)


# ---------------------------------------------------------------------------
# the rulings
# ---------------------------------------------------------------------------

def _transfer(conn, src, dst, pence, why):
    from db import purse
    try:
        return int(purse.transfer(conn, ("char", src), ("char", dst), int(pence), why, partial=False) or 0)
    except Exception as exc:
        print(f"[village-life] a payment did not move ({why}): {exc}")
        return 0


def rule_choice(ev, m, presider_is_lord, choice, conn):
    """The ruling's word for a matter: the lord's `choice` ('for' | 'against' | 'pay' | 'respite') or,
    by the reeve's rule, the custom of the village. -> one of for | against | pay | respite."""
    if choice in ("for", "against", "pay", "respite"):
        return choice
    kind = m["kind"]
    if kind == "wrong":
        return "for"                 # the custom: the bot is paid
    if kind == "debt":
        return "pay" if _gold(conn, m["respondent"]) > 0 else "respite"
    return "for" if _h01(f"{ev['id']}|{m['i']}|ruling") < 0.5 else "against"


def _owe(conn, debtor, creditor, pence, ev, m):
    try:
        from db import justice_engine as je
        je._owe(conn, debtor, creditor, int(pence), f"hm:{ev['id']}:{m['i']}", "amends",
                ev["start"] // 1440)
        return True
    except Exception as exc:
        print(f"[village-life] a debt not struck: {exc}")
        return False


def _apply(conn, ev, m, word, presider):
    """Do the ruling `word` on matter `m`: the money (purse.transfer to a real payee), the debt owed,
    the stocks. Returns {"winner", "loser", "moved", "stocks"} describing what was done."""
    a, b = m["claimant"], m["respondent"]
    res = {"winner": a, "loser": b, "moved": 0, "stocks": False}
    kind = m["kind"]
    if kind == "wrong":
        did = m.get("ref")
        if word == "for":
            moved = _transfer(conn, b, a, m["pence"], "hallmote amends")
            res["moved"] = moved
            if moved <= 0 and _alive(conn, b):
                res["stocks"] = True
        else:
            res["winner"], res["loser"] = b, a
        if did and (res["moved"] > 0 or res["stocks"] or word == "against"):
            try:
                from db import deeds
                deeds.set_outcome(conn, did, "hallmote", absolved=True, absolved_by=presider)
            except Exception as exc:
                print(f"[village-life] the wrong's outcome not set: {exc}")
    elif kind == "debt":
        if word == "pay":
            owed = int(m["pence"])
            pay = min(owed, _gold(conn, b))
            if pay > 0:
                try:
                    from db import justice_engine as je
                    r = je.pay_judgment(conn, b, a, m["ref"], pay)
                    res["moved"] = int(r.get("paid") or 0)
                except Exception as exc:
                    print(f"[village-life] a debt not paid: {exc}")
        else:
            res["winner"], res["loser"] = a, b
    else:                              # a neighbours' quarrel
        if word == "for":
            moved = _transfer(conn, b, a, m["pence"], f"hallmote {kind}")
            res["moved"] = moved
            if moved <= 0:
                m["owes"] = int(m["pence"]) if _owe(conn, b, a, m["pence"], ev, m) else 0
        else:
            res["winner"], res["loser"] = b, a
            payee = ev["reeve"]          # the court's time is paid to the one who keeps the court
            if payee and payee != a:
                res["moved"] = _transfer(conn, a, payee, COURT_FEE, "hallmote fee")
    return res


def _stocks(conn, ev, m, doer, presider, now_min, locations):
    """The petty wrong the doer cannot pay for: the stocks on the village's green, the spectacle
    public_justice draws (same crowd, same deed). -> the spectacle's id or ''."""
    from db import public_justice as pj
    vid = ev["village"]
    ev_id = f"ev_pj_hm_{ev['id']}_{m['i']}"
    if _one(conn, "MATCH (e:EventNode {id: $id}) RETURN e.id", {"id": ev_id}):
        return ev_id
    until = int(now_min) + STOCKS_MIN
    prow = _one(conn, "MATCH (c:Character {id: $id})-[:LOCATED_IN]->(l:LocationNode) "
                      "RETURN l.id ORDER BY l.id LIMIT 1", {"id": doer})
    prior_loc = prow[0] if prow else ""
    crime = m.get("crime") or ""
    pkind = pj.prop_kind_for("stocks", crime)
    conn.execute(
        "CREATE (e:EventNode {id: $id, description: $descr, "
        "type: $type, fort_id: '', room_id: $room, room_name: $rn, "
        "subject_id: $subj, target_id: '', thread_id: '', "
        "template_key: 'public_stocks', state: 'occurred', juiciness: 3, "
        "is_public: false, abs_minute: $abs, duration_min: $dur, "
        "created_date: $day, rumor_t0: 0, detail: $detail})",
        {"id": ev_id, "descr": f"{_name(conn, doer)} is set in the stocks on the green.",
         "type": pj.SPECTACLE_TYPE, "room": vid, "rn": ev["village_name"] or "", "subj": doer,
         "abs": int(now_min), "dur": STOCKS_MIN,
         "day": datetime.date.fromordinal(max(1, int(now_min) // 1440)),
         "detail": json.dumps({"case_id": "", "doom": "stocks", "prop_kind": pkind,
                               "county_id": ev["county"], "town": vid, "prior_loc": prior_loc,
                               "judge_id": presider, "by": "hallmote", "sentenced": int(now_min),
                               "crime": crime})})
    conn.execute("MATCH (c:Character {id: $id}) SET c.stocks_until_min = $u", {"id": doer, "u": until})
    conn.execute("MATCH (c:Character {id: $id})-[r:LOCATED_IN]->(:LocationNode) DELETE r", {"id": doer})
    conn.execute("MATCH (c:Character {id: $id}), (l:LocationNode {id: $l}) CREATE (c)-[:LOCATED_IN]->(l)",
                 {"id": doer, "l": vid})
    if isinstance(locations, dict):
        locations[doer] = vid
    try:
        from db import order_engine
        order_engine.give_order(conn, doer, "goto", vid, "the green",
                                min(STOCKS_MIN, order_engine.MAX_MINUTES), int(now_min), origin="stocks")
    except Exception as exc:
        print(f"[village-life] the stocks' order skipped: {exc}")
    from db import punishments as pun
    pun._bump_epochs()
    return ev_id


def _record(conn, ev, m, res, word, presider, witnesses, lord, now_min):
    """The public deed of one ruling, taught to the witnesses; a stocks matter's deed is
    public_justice's own. -> the deed id."""
    from db import deeds
    did = ""
    if m.get("spectacle"):
        s = pj_get(conn, m["spectacle"])
        if s:
            from db import public_justice as pj
            try:
                r = pj.record_seen(conn, s, None, int(now_min), None)
                return r.get("deed_id") or ""
            except Exception as exc:
                print(f"[village-life] the stocks' witnesses skipped: {exc}")
        return ""
    facts = [f"matter:{m['kind']}", f"ruling:{word}"]
    if m.get("crime"):
        facts.append(f"crime:{m['crime']}")
    did = deeds.record(conn, DEED_KIND, presider, victim_id=res["loser"], subject_ids=(res["winner"],),
                       place_id=ev["village"], county_id=ev["county"], minute=int(now_min), facts=facts,
                       ref_id=ev["id"], origin="play", crime_key="",
                       deed_id=f"deed_hm_{ev['id']}_{m['i']}", witnesses=()) or ""
    if did:
        conn.execute("MATCH (d:Deed {id: $d}) SET d.severity = $s", {"d": did, "s": int(DEED_SEVERITY)})
        sctx = {}
        for w in list(witnesses) + ([lord] if lord else []):
            if w and w != presider:
                deeds.learn(conn, w, did, "saw", int(now_min), queue=False, sctx=sctx)
    return did


def pj_get(conn, ev_id):
    from db import public_justice as pj
    return pj.get(conn, ev_id)


def settle_matter(conn, ev, m, choice, presider, now_min, witnesses, lord, locations):
    """Rule on one matter (by the lord's `choice` or the reeve's rule), mark it ruled. -> the matter."""
    if m["state"] != "open":
        return m
    lord_sat = bool(lord and presider == lord)
    word = rule_choice(ev, m, lord_sat, choice, conn)
    # the parties must still be alive and the debt still owed; else the matter falls quietly
    if not (_alive(conn, m["claimant"]) and _alive(conn, m["respondent"])):
        m.update(state="void", ruling="void", by=presider)
        return m
    if m["kind"] == "debt":
        row = _one(conn, "MATCH (a:Character {id: $a})-[r:OWES_DEBT]->(b:Character {id: $b}) "
                         "WHERE r.case_id = $k RETURN r.pence",
                   {"a": m["respondent"], "b": m["claimant"], "k": m["ref"]})
        if not row or int(row[0] or 0) <= 0:
            m.update(state="void", ruling="void", by=presider)
            return m
        m["pence"] = int(row[0])
    res = _apply(conn, ev, m, word, presider)
    m["ruling"], m["by"], m["state"] = word, presider, "ruled"
    m["paid"] = int(res["moved"])
    if lord_sat:
        # THE LORD'S PURPOSE (inn-arrival W9b): only when HE sat and ruled, never the reeve's rule
        try:
            from db import town_purpose
            town_purpose.fill_for_lord(conn, "hallmote", ev.get("village") or ev["id"], lord,
                                       now_min, why="a hallmote ruling")
        except Exception as exc:
            print(f"[village-life] purpose fill skipped: {exc}")
    if res["stocks"]:
        m["stocks"] = True
        try:
            m["spectacle"] = _stocks(conn, ev, m, m["respondent"], presider, now_min, locations)
        except Exception as exc:
            print(f"[village-life] the stocks not set: {exc}")
    try:
        m["deed"] = _record(conn, ev, m, res, word, presider, witnesses, lord, now_min)
    except Exception as exc:
        print(f"[village-life] a ruling's deed skipped: {exc}")
    return m


def close_sitting(conn, ev, now_min, locations=None):
    """The court rises: every matter still open is ruled by the reeve's rule (or, with no reeve
    living, falls). The witnesses are taken from the live map when the sitting is current, from the
    schedule's die alone when it is a catch-up. -> the sitting."""
    if ev["state"] not in ("scheduled", "sitting"):
        return ev
    reeve = ev["reeve"]
    if reeve and not _alive(conn, reeve):
        try:
            from db import reeves
            reeve = reeves.reeve_of(conn, ev["village"], create=False) or ""
        except Exception:
            reeve = ""
    if locations is None:
        try:
            import mainref
            m = mainref.live_main()
            locations = getattr(m, "character_locations", None) if m else None
        except Exception:
            locations = None
    live = bool(locations) and int(now_min) < ev["start"] + COURT_MIN + LEAVE_MIN + 60
    wit, lord = _witnesses(conn, ev, locations if live else None)
    ruled = 0
    if reeve:
        for m in ev["matters"]:
            if m["state"] == "open":
                settle_matter(conn, ev, m, None, reeve, ev["start"] + COURT_MIN, wit, lord, locations)
                ruled += 1
    else:
        for m in ev["matters"]:
            if m["state"] == "open":
                m["state"] = "void"
    presided = "lord" if any(m.get("by") == lord and lord for m in ev["matters"]) else ("reeve" if ruled else "")
    _save(conn, ev, "occurred", witnesses=wit, lord_present=bool(lord), presided=presided)
    if lord:
        try:
            from db import drama_engine as de
            de.mark_event_seen(conn, lord, ev["id"], int(now_min), "eyewitness")
        except Exception:
            pass
    return ev


# ---------------------------------------------------------------------------
# the lord presides (matters._adapt_village_court)
# ---------------------------------------------------------------------------

def matter_id(ev_id, i):
    return f"hallmote:{ev_id}:{int(i)}"


def open_cards(conn, pid, now_abs=None):
    """[(sitting, matter)] open before a sitting the lord is AT (his live location on the village's
    ground, the sitting's hours): the cards of his docket. Reads only."""
    out = []
    if not pid:
        return out
    try:
        if now_abs is None:
            from db import drama_engine as de
            now_abs = de.now_abs(conn)
        day = int(now_abs) // 1440
        locs = _locations()
        for ev in sittings_between(conn, day * 1440, day * 1440 + 1439):
            if ev["state"] not in ("scheduled", "sitting"):
                continue
            lo, op, cl, _lv = window(ev["start"])
            if not (op <= int(now_abs) < cl):
                continue
            _p, here = lord_on_ground(conn, ev["village"], locs)
            if not here:
                continue
            for m in ev["matters"]:
                if m["state"] == "open":
                    out.append((ev, m))
    except Exception as exc:
        print(f"[village-life] the lord's cards unread: {exc}")
    return out


def card_parts(conn, ev, m):
    """The fixed narration of a card: line, lede and the verbs [(verb id, label_hint)]."""
    a, b = _name(conn, m["claimant"]), _name(conn, m["respondent"])
    v = ev["village_name"] or "the village"
    if m["kind"] == "boundary":
        line = f"{a} says {b} has ploughed over the boundary between their strips"
    elif m["kind"] == "stray":
        line = f"{a} says {b}'s beast strayed into the crops"
    elif m["kind"] == "debt":
        line = f"{a} asks that {b} pay what is owed ({m['pence']}d)"
    else:
        line = f"{a} asks amends of {b} for a wrong ({m['crime'] or 'trespass'})"
    lede = f"The manor court at {v}: {line}. The reeve waits on your word."
    if m["kind"] == "debt":
        verbs = ["hm_pay", "hm_respite"]
    else:
        verbs = ["hm_for", "hm_against"]
    return {"line": line, "lede": lede, "verbs": verbs, "village": v}


def answer(conn, pid, m_ref, verb):
    """The lord rules on a matter: re-checks on the server that he stands on the village's ground
    and that the sitting is open. -> {ok, reason, lines}."""
    ev = get(conn, m_ref.get("ev") or "")
    if not ev or ev["state"] not in ("scheduled", "sitting"):
        return {"ok": False, "reason": "The court is not sitting.", "lines": []}
    from db import drama_engine as de
    now = de.now_abs(conn)
    lo, op, cl, _lv = window(ev["start"])
    if not (op <= now < cl):
        return {"ok": False, "reason": "The court is not sitting now.", "lines": []}
    _p, here = lord_on_ground(conn, ev["village"])
    if not here:
        return {"ok": False, "reason": "You are not at the manor court.", "lines": []}
    idx = int(m_ref.get("i", -1))
    m = next((x for x in ev["matters"] if x["i"] == idx), None)
    if not m or m["state"] != "open":
        return {"ok": False, "reason": "That matter is already settled.", "lines": []}
    choice = {"hm_for": "for", "hm_against": "against", "hm_pay": "pay", "hm_respite": "respite"}.get(verb)
    if not choice or (choice in ("pay", "respite")) != (m["kind"] == "debt"):
        return {"ok": False, "reason": "That is not a word for this matter.", "lines": []}
    wit, lord = _witnesses(conn, ev, _locations())
    settle_matter(conn, ev, m, choice, pid, now, wit, pid, _locations())
    lines = result_lines(conn, ev, m)
    if all(x["state"] != "open" for x in ev["matters"]):
        _save(conn, ev, "occurred", witnesses=wit, lord_present=True, presided="lord")
        try:
            de.mark_event_seen(conn, pid, ev["id"], int(now), "eyewitness")
        except Exception:
            pass
    else:
        _save(conn, ev)
    return {"ok": True, "reason": "", "lines": lines}


def result_lines(conn, ev, m):
    """Fixed narration of what a ruling did (the answer's lines)."""
    a, b = _name(conn, m["claimant"]), _name(conn, m["respondent"])
    if m["state"] == "void":
        return ["The matter falls: one of them is gone, or the debt is paid."]
    out = []
    if m["kind"] == "debt":
        if m["ruling"] == "pay":
            out.append(f"{b} is ordered to pay {a}; {m['paid']}d changes hands." if m["paid"]
                       else f"{b} has nothing to pay with; the debt stands.")
        else:
            out.append(f"{b} is given respite; the debt stands.")
    elif m["kind"] == "wrong":
        if m["ruling"] == "for":
            out.append(f"{b} is ordered to make amends to {a}: {m['paid']}d." if m["paid"]
                       else f"{b} cannot pay; he is set in the stocks.")
        else:
            out.append("The wrong is let pass.")
    else:
        if m["ruling"] == "for":
            out.append(f"The claim is upheld; {b} pays {a} {m['paid']}d." if m["paid"]
                       else f"The claim is upheld; {b} owes {a} {m.get('owes', 0)}d.")
        else:
            out.append(f"The claim is dismissed; {a} stands the court's fee." if m["paid"]
                       else "The claim is dismissed.")
    return out


# ---------------------------------------------------------------------------
# the schedule's questions (schedule_model.resolve_schedule asks them)
# ---------------------------------------------------------------------------

def schedule_for(conn, cid, settlement, g_date, minutes):
    """The court's activity for `cid` in this village at this minute, or None: the reeve who presides,
    a party to a matter, a watcher (the soul's own die). Watchers & parties filter in/out softly."""
    if not settlement or settlement.get("type") != "Village":
        return None
    ev = sitting_on(conn, settlement["id"], g_date)
    if not ev or ev["state"] == "stale" or not ev["reeve"]:
        return None
    m = _ord(g_date) * 1440 + int(minutes or 0) % 1440
    lo, _op, _cl, leave = window(ev["start"])
    if not (lo - 8 <= m < leave + 10):
        return None
    if cid == ev["reeve"]:
        return {"activity": ACT_COURT_REEVE, "node": settlement} if lo <= m < leave else None
    import world_clock
    dk = str(g_date or "")
    s_lo = lo + world_clock.phase_jitter(cid, dk, "hm_in", -6, 12)
    s_hi = leave + world_clock.phase_jitter(cid, dk, "hm_out", -10, 8)
    if not (s_lo <= m < s_hi):
        return None
    for mt in ev["matters"]:
        if cid in (mt["claimant"], mt["respondent"]) and mt["state"] in ("open", "ruled"):
            return {"activity": ACT_COURT_PARTY, "node": settlement}
    if _h01(f"{cid}|{ev['id']}|watch") < WATCH_SHARE:
        return {"activity": ACT_COURT_WATCH, "node": settlement}
    return None


def cast_ids(conn, vid, g_date, minute):
    """The cids the street must draw first while the court holds the green: the reeve and the parties
    (the watchers come as the budget allows). Empty on any day with no sitting."""
    ev = sitting_on(conn, vid, g_date)
    if not ev or ev["state"] == "stale" or not ev["reeve"]:
        return set()
    m = _ord(g_date) * 1440 + int(minute or 0) % 1440
    lo, _op, _cl, leave = window(ev["start"])
    if not (lo <= m < leave):
        return set()
    out = {ev["reeve"]}
    for mt in ev["matters"]:
        out.add(mt["claimant"])
        out.add(mt["respondent"])
    return out


def child_at_play(conn, cid, settlement, g_date, hour, dob=None, minute=None):
    """The children's play: a village child (CHILD_FROM..CHILD_TO years) is on the green by day on a
    keyed die. When `minute` is passed, edges and play buckets are soul-phased so children filter."""
    if not settlement or settlement.get("type") != "Village" or g_date is None:
        return None
    eff_h = hour
    if minute is not None:
        import world_clock
        mod = (int(minute) + world_clock.phase_jitter(cid, str(g_date), "play_sh", -15, 15)) % 1440
        eff_h = mod // 60
        bucket = (mod + world_clock.phase_jitter(cid, "play", "ph", 0, 119)) // 120
    else:
        bucket = hour // 3
    if eff_h not in PLAY_HOURS:
        return None
    if dob is None:
        r = _one(conn, "MATCH (c:Character {id: $c}) RETURN c.dob", {"c": cid})
        dob = r[0] if r else None
    if dob is None:
        return None
    if hasattr(dob, "hour"):
        dob = dob.date()
    age = g_date.year - dob.year - ((g_date.month, g_date.day) < (dob.month, dob.day))
    if not (CHILD_FROM <= age < CHILD_TO):
        return None
    if _h01(f"{cid}|{g_date}|play|{bucket}") >= PLAY_P:
        return None
    return {"activity": ACT_PLAY, "node": settlement}


# ---------------------------------------------------------------------------
# the street: the green, the court's ring (world_api.world_settlement_life)
# ---------------------------------------------------------------------------

def green_view(plan):
    """{"x", "z", "r"} of the village's green for the life endpoint, or None for a place with none."""
    if plan is None or not getattr(plan, "village", False):
        return None
    g = plan.green()
    return {"x": round(float(g[0]), 2), "z": round(float(g[1]), 2), "r": round(float(g[2]), 2)} if g else None


def dress_street(conn, settlement_id, people, plan, now_min):
    """The court's ring: the reeve at the green's middle, the parties before him, the watchers
    about, each turned to him. Only the people the street already drew are moved. -> how many."""
    if plan is None or not people or not getattr(plan, "village", False):
        return 0
    if not any((p.get("activity") in COURT_ACTS) for p in people):
        return 0
    g = plan.green()
    if not g:
        return 0
    gx, gz, gr = g
    n = 0
    for p in people:
        act = p.get("activity")
        if act not in COURT_ACTS:
            continue
        if act == ACT_COURT_REEVE:
            p["x"], p["z"] = float(gx), float(gz)
            p["face"] = [float(gx), float(gz + 4.0)]
        else:
            p["face"] = [float(gx), float(gz)]
        n += 1
    return n


# ---------------------------------------------------------------------------
# the calendar (calendar_view._entries_for calls this)
# ---------------------------------------------------------------------------

def calendar_lines(conn, villages, d):
    """[(title, minute, until, place, place_id)] of the manor courts that sit on date `d` in the
    lord's own villages: a pure function of the date (the custom of the county)."""
    out = []
    for vid, vname in villages or ():
        try:
            if is_court_day(conn, vid, d):
                out.append((f"The manor court at {vname}" if vname else "The manor court",
                            COURT_HOUR * 60, COURT_HOUR * 60 + COURT_MIN, vname or None, vid))
        except Exception:
            pass
    return out
