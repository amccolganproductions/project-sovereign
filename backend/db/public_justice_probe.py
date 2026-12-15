"""
public_justice_probe.py - PUBLIC JUSTICE SEEN IN THE TOWN (Living Towns P6, db/public_justice.py).

Run through the runner (it hands this probe a pristine world copy):
    backend/.venv/Scripts/python.exe backend/db/run_probes.py --probe public_justice_probe

Sections:
  S. staging    - the lord's stocks are set for NOON of the county town's next MARKET day, on its
                  green: nothing happens to the soul before then; the case is settled; a doom is
                  not given twice; his calendar shows it (he doomed it)
  F. the stocks - at noon the soul is set on the green for the term; his schedule says so; a
                  share of the town's own people come to watch for the hour (the schedule's die)
                  and only they, with whoever stood on the street and the lord, are WITNESSES:
                  each knows the public_punishment deed ('saw', the lord its actor) and the crime
                  ('moot'); a written townsman who stayed away, a thin soul and a soul of another
                  town learn nothing; a witness who values Just thinks the better of the lord, one
                  who values Arbitrary the worse; after the hour the crowd goes back to its day
  L. the street - dress_street stands the condemned at the green and the watchers round it, each
                  turned to it; the lash kneels
  W. the lash   - staged the same way; at noon health -25 and the kneel; a Forgiving witness
                  thinks the worse of the judge
  H. the shire  - the sheriff's rope is a hanging at the next dawn on the green (condemned, not
                  dead); its judge of record is the sheriff; the lord, whose county it is, is sent
                  word on the rope's own node and the calendar shows it only once that word has
                  reached him; at dawn it is done and the crowd judges the SHERIFF (a Compassionate
                  witness the worse)
  N. NEGATIVE   - PUBLIC_JUSTICE_NEGATIVE=1 turns the staging off (the old at-once stocks):
                  section S must fail.
"""
import datetime
import json
import os
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.dirname(HERE))
if not os.environ.get("SOVEREIGN_WORLD_DIR"):
    print("REFUSING to run: SOVEREIGN_WORLD_DIR unset - use the runner "
          "(the live world must never be opened by a probe).")
    sys.exit(2)
os.environ.setdefault("SOVEREIGN_NO_LLM", "1")

import kuzu  # noqa: E402
from db import probe_fixtures  # noqa: E402
from db import world_paths  # noqa: E402
from db import justice_model as jm  # noqa: E402
from db import justice_engine as je  # noqa: E402
from db import punishments as pun  # noqa: E402
from db import public_justice as pj  # noqa: E402
from db import deeds  # noqa: E402
from db import virtues  # noqa: E402
from db import calendar_view as cv  # noqa: E402
from db.schedule_model import resolve_schedule, _is_market_day  # noqa: E402

NEGATIVE = os.environ.get("PUBLIC_JUSTICE_NEGATIVE") == "1"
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


def _one(conn, q, p=None):
    r = _rows(conn, q, p)
    return r[0] if r else None


def _today_ord(conn):
    row = _one(conn, "MATCH (g:GameState) RETURN g.current_date")
    return row[0].toordinal() if row and row[0] else 389000


def _set_clock(conn, abs_min):
    d = datetime.date.fromordinal(int(abs_min) // 1440)
    conn.execute("MATCH (g:GameState) SET g.current_date = $d, g.current_time = $t",
                 {"d": d, "t": int(abs_min) % 1440})


def _soul(conn, cid, at=None, values=None, placeholder=False, health=100, noble=False):
    conn.execute("MATCH (c:Character {id: $id}) DETACH DELETE c", {"id": cid})
    probe_fixtures.create_cypher(conn, "CREATE (c:Character {id: $id, name: $id, gold: 0, "
                                       "health: $h})", {"id": cid, "h": int(health)})
    conn.execute("MATCH (c:Character {id: $id}) SET c.is_placeholder = $p, c.is_noble = $n, "
                 "c.values = $v, c.dob = $dob",
                 {"id": cid, "p": bool(placeholder), "n": bool(noble),
                  "v": list(values or []), "dob": datetime.date(1030, 3, 1)})
    if at:
        conn.execute("MATCH (c:Character {id: $id}), (l:LocationNode {id: $l}) "
                     "CREATE (c)-[:LOCATED_IN]->(l)", {"id": cid, "l": at})


def _where(conn, cid):
    row = _one(conn, "MATCH (c:Character {id: $id})-[:LOCATED_IN]->(l:LocationNode) "
                     "RETURN l.id", {"id": cid})
    return row[0] if row else None


def _case(conn, key, crime, who, county, victim="", accuser="", court="hall",
          state="accused", minted=1440 * 400):
    conn.execute("MATCH (k:CaseNode {id: $id}) DELETE k", {"id": f"case_{key}"})
    cid = je.mint_case(conn, key, crime, accused_id=who, victim_id=victim, accuser_id=accuser,
                       county_id=county, court=court, minted_minute=minted, state=state,
                       detail={"identified": True})
    return je.case_of(conn, cid)


def _drawn(cid, ev_id, doom):
    return pj._h01(f"{cid}|{ev_id}|watch") < pj.CROWD_SHARE[doom]


def _pick(prefix, ev_id, doom, want, n):
    """`n` ids with this prefix whose crowd die says `want` (drawn or not) for this event."""
    out, i = [], 0
    while len(out) < n and i < 500:
        cid = f"{prefix}{i}"
        if _drawn(cid, ev_id, doom) == want:
            out.append(cid)
        i += 1
    return out


def _knows(conn, cid, did):
    return (deeds.via_of(conn, cid, did) or None) if did else None


def _esteem(conn, a, b):
    return int(virtues.esteem_row(conn, a, b)["score"])


def _cal(conn, pid, minute):
    d = datetime.date.fromordinal(int(minute) // 1440)
    view = cv.month_view(conn, pid, d, 1)
    for day in view.get("days") or []:
        if day.get("iso") == d.isoformat():
            return [e for e in day.get("entries") or [] if e.get("kind") == "justice"]
    return []


def _pick_town(conn, pid):
    """(county, town): the player's own county's town first (the word to him needs it), else
    the first county with a town."""
    towns = []
    for (cty,) in _rows(conn, "MATCH (c:LocationNode) WHERE c.type = 'County' "
                              "RETURN c.id ORDER BY c.id"):
        t = pun._town_of(conn, cty)
        if t:
            towns.append((cty, t[0]))
    mine = [ct for ct in towns if je._county_lord_is_player(conn, ct[0])]
    return (mine or towns or [(None, None)])[0], bool(mine)


# ---------------------------------------------------------------------------
# S + F. the stocks
# ---------------------------------------------------------------------------

def section_sf(conn, county, town, other_town, pid):
    print("\nS. staging the stocks")
    _soul(conn, "pj_s_thief", at=town)
    _soul(conn, "pj_s_eye", at=town)
    case = _case(conn, "pj_s", "theft", "pj_s_thief", county, victim="pj_s_eye",
                 accuser="pj_s_eye")
    base = (_today_ord(conn) + 20) * 1440 + 9 * 60 + 30
    _set_clock(conn, base)
    r = je.apply_doom(conn, case, "stocks", by="lord", at_abs=base)
    check("the stocks are spoken", r.get("ok") and r.get("doom") == "stocks", str(r))
    ev_id = f"ev_pj_{case['id']}"
    s = pj.get(conn, ev_id)
    check("a spectacle is staged on the county town's green",
          bool(s) and s["state"] == "scheduled" and s["town"] == town and s["doom"] == "stocks",
          str(s))
    if not s:
        return None
    noon = s["start"]
    nd = datetime.date.fromordinal(noon // 1440)
    check("...at NOON of the town's next MARKET day, after the doom",
          noon > base and noon % 1440 == pj.SPECTACLE_HOUR * 60 and _is_market_day(town, nd)
          and noon - base < 8 * 1440, f"noon={noon} base={base} market={_is_market_day(town, nd)}")
    until = _one(conn, "MATCH (c:Character {id: 'pj_s_thief'}) "
                       "RETURN coalesce(c.stocks_until_min, 0)")
    check("nothing is done to the soul before then (not in the stocks)",
          int(until[0]) == 0 and not pun.in_stocks(conn, "pj_s_thief", base + 5), str(until))
    c2 = je.case_of(conn, case["id"])
    check("the case is settled with the doom written on it",
          c2["state"] == "settled" and (c2["detail_obj"].get("doom") or {}).get("kind") == "stocks")
    again = je.apply_doom(conn, c2, "stocks", by="lord", at_abs=base + 5)
    n_ev = _one(conn, "MATCH (e:EventNode) WHERE e.type = 'public_justice' AND "
                      "e.subject_id = 'pj_s_thief' RETURN count(e)")
    check("a doom already given is not given twice (one spectacle)",
          again.get("ok") is False and int(n_ev[0]) == 1, f"{again} {n_ev}")
    check("the judge of record is the lord (his chair)", s["judge_id"] == pid, str(s["judge_id"]))
    cal = _cal(conn, pid, noon)
    check("his calendar shows it on the day at noon (he doomed it)",
          len(cal) == 1 and cal[0].get("minute") == 720 and "stocks" in cal[0]["title"]
          and cal[0].get("place_id") == town, str(cal))
    _set_clock(conn, noon - 60)
    before = resolve_schedule(conn, "pj_s_thief")
    check("an hour before noon his day is his own",
          (before or {}).get("activity") not in pj.HELD, str(before))

    print("\nF. the stocks on market day")
    watch = _pick("00pj_w", ev_id, "stocks", True, 3)
    away = _pick("00pj_a", ev_id, "stocks", False, 1)
    _soul(conn, watch[0], at=town, values=["Just", "Honest"])
    _soul(conn, watch[1], at=town, values=["Arbitrary", "Greedy"])
    _soul(conn, watch[2], at=town, values=["Calm"])
    _soul(conn, away[0], at=town, values=["Just"])
    thin = _pick("00pj_t", ev_id, "stocks", True, 1)[0]
    _soul(conn, thin, at=town, values=["Just"], placeholder=True)
    far = "00pj_far"
    _soul(conn, far, at=other_town, values=["Just"])
    street = "00pj_street"            # stood on the street in the live map, not drawn by the die
    if _drawn(street, ev_id, "stocks"):
        street = _pick("00pj_st", ev_id, "stocks", False, 1)[0]
    _soul(conn, street, at=town, values=["Just"])
    e0 = {w: _esteem(conn, w, pid) for w in watch[:2]}
    _set_clock(conn, noon + 10)
    w_sched = resolve_schedule(conn, watch[0])
    a_sched = resolve_schedule(conn, away[0])
    check("at noon the die sends a townsman to watch the stocks",
          (w_sched or {}).get("activity") == pj.WATCH_ACTS["stocks"]
          and ((w_sched or {}).get("node") or {}).get("id") == town, str(w_sched))
    check("...and leaves another to his day", (a_sched or {}).get("activity") not in pj.WATCHING,
          str(a_sched))
    fired = pj.fire_due(conn, noon, blocked=set(), locations={pid: town, street: town})
    check("noon comes: the stocks are done", fired == [ev_id], str(fired))
    s = pj.get(conn, ev_id)
    until = _one(conn, "MATCH (c:Character {id: 'pj_s_thief'}) RETURN c.stocks_until_min")
    check("the soul is SET on the green for the term from noon",
          _where(conn, "pj_s_thief") == town and int(until[0]) == noon + jm.STOCKS_MIN
          and s["state"] == "occurred", f"{_where(conn, 'pj_s_thief')} {until}")
    held = resolve_schedule(conn, "pj_s_thief")
    check("his schedule holds him there: in the stocks",
          (held or {}).get("activity") == pj.SUBJECT_ACTS["stocks"]
          and ((held or {}).get("node") or {}).get("id") == town, str(held))
    did = f"deed_pj_{case['id']}"
    dd = deeds.get(conn, did)
    check("the PUBLIC deed is recorded: the lord its actor, the condemned its victim",
          bool(dd) and dd["kind"] == pj.DEED_KIND and "doom:stocks" in (dd.get("facts") or []),
          str(dd))
    cast = {c: r for c, r in deeds.involved(conn, did)} if dd else {}
    check("...cast: actor = the lord, victim = the thief",
          cast.get(pid) == "actor" and cast.get("pj_s_thief") == "victim", str(cast))
    wit = set(s["detail"].get("witnesses") or [])
    check("the WITNESSES are the drawn crowd and the street (written souls who were there)",
          set(watch) <= wit and street in wit, f"{sorted(wit)}")
    check("...each SAW the deed",
          all(_knows(conn, w, did) == "saw" for w in watch + [street]),
          str({w: _knows(conn, w, did) for w in watch + [street]}))
    crime = je._deed_id_of(conn, je.case_of(conn, case["id"]))
    check("...and the crime is cried to them ('moot')",
          bool(crime) and all(_knows(conn, w, crime) in ("moot", "saw", "did") for w in watch),
          str({w: _knows(conn, w, crime) for w in watch}))
    check("a townsman who stayed at his day learns nothing (no omniscient town)",
          away[0] not in wit and _knows(conn, away[0], did) is None
          and _knows(conn, away[0], crime) is None,
          f"{_knows(conn, away[0], did)} {_knows(conn, away[0], crime)}")
    check("a thin soul holds no deed; a soul of another town learns nothing",
          _knows(conn, thin, did) is None and _knows(conn, far, did) is None
          and _knows(conn, far, crime) is None)
    check("the lord on the street saw it (and is the doer of it)",
          bool(s["detail"].get("lord_present")) and _knows(conn, pid, did) in ("did", "saw"),
          str(_knows(conn, pid, did)))
    e1 = {w: _esteem(conn, w, pid) for w in watch[:2]}
    check("a witness who values Just thinks the better of the lord",
          e1[watch[0]] > e0[watch[0]], f"{e0} -> {e1}")
    check("...one who values Arbitrary the worse (the axis rule)",
          e1[watch[1]] < e0[watch[1]], f"{e0} -> {e1}")
    _set_clock(conn, noon + pj.CROWD_MIN + 10)
    after = resolve_schedule(conn, watch[0])
    still = resolve_schedule(conn, "pj_s_thief")
    check("after the hour the crowd goes back to its day; the thief is still held",
          (after or {}).get("activity") not in pj.WATCHING
          and (still or {}).get("activity") == pj.SUBJECT_ACTS["stocks"], f"{after} {still}")
    again = pj.fire_due(conn, noon + 100, blocked=set(), locations={})
    check("a spectacle is not done twice", again == [], str(again))
    pun.release_stocks(conn, noon + jm.STOCKS_MIN)
    _set_clock(conn, noon + jm.STOCKS_MIN + 5)
    free = resolve_schedule(conn, "pj_s_thief")
    check("the term runs out: his day is his own again",
          (free or {}).get("activity") not in pj.HELD and not pun.in_stocks(
              conn, "pj_s_thief", noon + jm.STOCKS_MIN + 5), str(free))
    return {"ev": ev_id, "noon": noon, "watch": watch}


# ---------------------------------------------------------------------------
# L. the street
# ---------------------------------------------------------------------------

class _Rect:
    def __init__(self, x, z, hw, hl):
        self.x, self.z, self.hw, self.hl = x, z, hw, hl

    def world(self, u, v):
        return self.x + u, self.z + v


class _Plan:
    def __init__(self):
        self.market = _Rect(100.0, 80.0, 12.0, 9.0)
        self.cx, self.cz = 100.0, 80.0


def section_l(conn, town, st):
    print("\nL. the street")
    if not st:
        check("the stocks staged (section F) for the street's check", False)
        return
    plan = _Plan()
    m = st["noon"] + 20
    people = [{"id": "pj_s_thief", "x": 0.0, "z": 0.0, "activity": "At the market"},
              {"id": st["watch"][0], "x": 0.0, "z": 0.0, "activity": pj.WATCH_ACTS["stocks"]},
              {"id": "someone_else", "x": 5.0, "z": 5.0, "activity": "At the market"}]
    n = pj.dress_street(conn, town, people, plan, m)
    sx, sz = pj.spot(plan)
    c, w, o = people
    import math
    check("the condemned stands at the green by the market cross, held, turned to the square",
          n == 2 and (c["x"], c["z"]) == (sx, sz) and c.get("held") == "stocks"
          and c.get("posture") == "seat" and c.get("held_spot") == [sx, sz]
          and c.get("activity") == pj.SUBJECT_ACTS["stocks"] and c.get("face"), str(c))
    d = math.hypot(w["x"] - sx, w["z"] - sz)
    check("a watcher stands in the ring round it, turned to it",
          3.0 <= d <= 7.0 and w.get("face") == [sx, sz], f"{w} d={d}")
    check("a soul at her own business is left where she is",
          (o["x"], o["z"]) == (5.0, 5.0) and "face" not in o, str(o))
    later = [{"id": "pj_s_thief", "x": 1.0, "z": 1.0, "activity": "x"}]
    pj.dress_street(conn, town, later, plan, st["noon"] + jm.STOCKS_MIN + 5)
    check("after the term the street draws him as it would anyone",
          (later[0]["x"], later[0]["z"]) == (1.0, 1.0) and "held" not in later[0], str(later))


# ---------------------------------------------------------------------------
# W. the lash
# ---------------------------------------------------------------------------

def section_w(conn, county, town, pid):
    print("\nW. the lash")
    _soul(conn, "pj_w_brute", at=town, health=80)
    _soul(conn, "pj_w_eye", at=town)
    case = _case(conn, "pj_w", "assault", "pj_w_brute", county, victim="pj_w_eye",
                 accuser="pj_w_eye")
    base = (_today_ord(conn) + 40) * 1440 + 9 * 60 + 30
    _set_clock(conn, base)
    r = je.apply_doom(conn, case, "flog", by="lord", at_abs=base)
    ev_id = f"ev_pj_{case['id']}"
    s = pj.get(conn, ev_id)
    h0 = _one(conn, "MATCH (c:Character {id: 'pj_w_brute'}) RETURN c.health")[0]
    check("the lash is spoken and staged for a market-day noon; no stroke yet",
          r.get("ok") and bool(s) and s["doom"] == "flog" and int(h0) == 80, f"{r} {s} {h0}")
    if not s:
        return
    noon = s["start"]
    fw = _pick("00pj_fw", ev_id, "flog", True, 1)[0]
    _soul(conn, fw, at=town, values=["Forgiving"])
    e0 = _esteem(conn, fw, pid)
    _set_clock(conn, noon)
    pj.fire_due(conn, noon, blocked=set(), locations={})
    h1 = _one(conn, "MATCH (c:Character {id: 'pj_w_brute'}) RETURN c.health")[0]
    check("at noon the lash falls (health -25)", int(h1) == 55, str(h1))
    _set_clock(conn, noon + 10)
    kneel = resolve_schedule(conn, "pj_w_brute")
    check("...and he is held on the green for it",
          (kneel or {}).get("activity") == pj.SUBJECT_ACTS["flog"], str(kneel))
    people = [{"id": "pj_w_brute", "x": 0.0, "z": 0.0, "activity": "x"}]
    pj.dress_street(conn, town, people, _Plan(), noon + 10)
    check("...kneeling", people[0].get("posture") == "kneel" and people[0].get("held") == "flog",
          str(people))
    _set_clock(conn, noon + pj.FLOG_HOLD_MIN + 5)
    up = resolve_schedule(conn, "pj_w_brute")
    check("the hold ends with the lash's half hour",
          (up or {}).get("activity") not in pj.HELD, str(up))
    check("a Forgiving witness thinks the worse of the lord for the lash",
          _esteem(conn, fw, pid) < e0, f"{e0} -> {_esteem(conn, fw, pid)}")


# ---------------------------------------------------------------------------
# H. the shire's rope
# ---------------------------------------------------------------------------

def section_h(conn, county, town, pid, mine):
    print("\nH. the sheriff's hanging")
    from db import death_engine, drama_engine as de, shire_session
    death_engine.ensure_schema(conn)
    sheriff = shire_session.sheriff_of(conn, county, create=True)
    check("the county has a sheriff", bool(sheriff), str(sheriff))
    _soul(conn, "pj_h_red", at=town)
    _soul(conn, "pj_h_eye", at=town)
    case = _case(conn, "pj_h", "murder", "pj_h_red", county, victim="pj_h_eye",
                 accuser="pj_h_eye", court="shire", state="bound_over")
    at = (_today_ord(conn) + 60) * 1440 + jm.SHIRE_HOUR * 60
    _set_clock(conn, at)
    r = je.apply_doom(conn, case, "hang", by="shire", at_abs=at)
    alive = _one(conn, "MATCH (c:Character {id: 'pj_h_red'}) RETURN coalesce(c.is_dead, false)")
    ev_id = pun.exec_event_id(case["id"])
    s = pj.get(conn, ev_id)
    check("the shire's rope waits for the next dawn on the green (condemned, alive)",
          r.get("ok") and r.get("kind") == "condemned" and alive and not alive[0]
          and bool(s) and s["doom"] == "hang" and s["town"] == town, f"{r} {s}")
    if not s:
        return
    dawn = s["start"]
    check("...its judge of record is the sheriff, never the lord",
          s["judge_id"] == sheriff and s["judge_id"] != pid, str(s["judge_id"]))
    det = json.loads(_one(conn, "MATCH (e:EventNode {id: $id}) RETURN e.detail",
                          {"id": ev_id})[0] or "{}")
    if mine:
        check("the lord's county: word of it is sent him on the rope's own node",
              isinstance(det.get("word"), dict) and det["word"].get("kind") == "public_justice",
              str(det.get("word")))
        facts = " ".join((det.get("word") or {}).get("facts") or [])
        check("...the word says what, when and where",
              "hanged at dawn" in facts and (s["town_name"] or "") in facts, facts)
    check("until it reaches him his calendar does not show it", _cal(conn, pid, dawn) == [],
          str(_cal(conn, pid, dawn)))
    de.mark_event_seen(conn, pid, ev_id, at + 60, "letter")   # what the word's delivery does
    cal = _cal(conn, pid, dawn)
    check("once told, his calendar shows the hanging at dawn",
          len(cal) == 1 and "hanged" in cal[0]["title"] and cal[0].get("minute") == dawn % 1440,
          str(cal))
    cw = _pick("00pj_hw", ev_id, "hang", True, 1)[0]
    _soul(conn, cw, at=town, values=["Compassionate"])
    e0 = _esteem(conn, cw, sheriff)
    _set_clock(conn, dawn - 10)
    gather = resolve_schedule(conn, cw)
    check("before the dawn the crowd gathers on the green",
          (gather or {}).get("activity") == pj.WATCH_ACTS["hang"], str(gather))
    pun.fire_due_executions(conn, dawn, blocked=set(), locations=None)
    dead = _one(conn, "MATCH (c:Character {id: 'pj_h_red'}) RETURN coalesce(c.is_dead, false), "
                      "c.death_cause")
    check("at dawn the rope is done (cause 'execution')",
          dead and dead[0] and dead[1] == "execution", str(dead))
    did = f"deed_pj_{case['id']}"
    cast = {c: r for c, r in deeds.involved(conn, did)}
    check("the public deed names the SHERIFF its actor",
          cast.get(sheriff) == "actor" and pid not in cast, str(cast))
    check("the crowd saw it", _knows(conn, cw, did) == "saw", str(_knows(conn, cw, did)))
    check("a Compassionate witness thinks the worse of the sheriff",
          _esteem(conn, cw, sheriff) < e0, f"{e0} -> {_esteem(conn, cw, sheriff)}")


# ---------------------------------------------------------------------------
# X. a CATCH-UP (a multi-day Wait or Span: the day pass runs once at the end)  (review 2026-11-12)
# ---------------------------------------------------------------------------

def section_x(conn, county, town, pid):
    print("\nX. the catch-up after a jump")
    # X1: the stocks whose noon was missed AND whose whole term has run by the time the pass comes
    # are opened in the same call (fire_due sets the term; release_stocks must run after it)
    _soul(conn, "pj_x_thief", at=town)
    _soul(conn, "pj_x_eye", at=town)
    case = _case(conn, "pj_x1", "theft", "pj_x_thief", county, victim="pj_x_eye", accuser="pj_x_eye")
    base = (_today_ord(conn) + 70) * 1440 + 9 * 60 + 30
    _set_clock(conn, base)
    je.apply_doom(conn, case, "stocks", by="lord", at_abs=base)
    s = pj.get(conn, f"ev_pj_{case['id']}")
    check("X1 a stocks is staged", bool(s) and s["state"] == "scheduled", str(s))
    if not s:
        return
    late = s["start"] + jm.STOCKS_MIN + 600
    _set_clock(conn, late)
    pun.run_due(conn, late)
    until = _one(conn, "MATCH (c:Character {id: 'pj_x_thief'}) RETURN coalesce(c.stocks_until_min, 0)")
    check("X1 a jump past noon AND the whole term: the stocks are done and OPENED in one pass "
          "(she is not left locked past her term)",
          pj.get(conn, s["id"])["state"] == "occurred" and int(until[0]) == 0, f"{until}")

    # X2: a lash done by a catch-up does not pull the soul out of her bed onto the green
    _soul(conn, "pj_x_brute", at=town, health=80)
    _soul(conn, "pj_x_eye2", at=town)
    case2 = _case(conn, "pj_x2", "assault", "pj_x_brute", county, victim="pj_x_eye2", accuser="pj_x_eye2")
    base2 = (_today_ord(conn) + 80) * 1440 + 9 * 60 + 30
    _set_clock(conn, base2)
    je.apply_doom(conn, case2, "flog", by="lord", at_abs=base2)
    s2 = pj.get(conn, f"ev_pj_{case2['id']}")
    if s2:
        locs = {}
        pj.fire_due(conn, s2["start"] + 2 * 1440, blocked=set(), locations=locs)
        check("X2 a lash done days late (past its kneel) leaves her where she was: not put on the green",
              pj.get(conn, s2["id"])["state"] == "occurred" and "pj_x_brute" not in locs, str(locs))
        _soul(conn, "pj_x_brute2", at=town, health=80)
        case3 = _case(conn, "pj_x3", "assault", "pj_x_brute2", county, victim="pj_x_eye2",
                      accuser="pj_x_eye2")
        base3 = (_today_ord(conn) + 90) * 1440 + 9 * 60 + 30
        _set_clock(conn, base3)
        je.apply_doom(conn, case3, "flog", by="lord", at_abs=base3)
        s3 = pj.get(conn, f"ev_pj_{case3['id']}")
        locs3 = {}
        pj.fire_due(conn, s3["start"], blocked=set(), locations=locs3)
        check("X2 ...but a lash done ON TIME is held on the green, as before",
              locs3.get("pj_x_brute2") == town, str(locs3))

    # X3: a hanging done days after its dawn is seen by the schedule's crowd only - never by whoever
    # happens to stand on the street (the lord too) days later
    _soul(conn, "pj_x_red", at=town)
    sheriff_case = _case(conn, "pj_x4", "murder", "pj_x_red", county, victim="pj_x_eye", accuser="pj_x_eye",
                         court="shire", state="bound_over")
    at_ = (_today_ord(conn) + 100) * 1440 + jm.SHIRE_HOUR * 60
    _set_clock(conn, at_)
    je.apply_doom(conn, sheriff_case, "hang", by="shire", at_abs=at_)
    ev_id = pun.exec_event_id(sheriff_case["id"])
    s4 = pj.get(conn, ev_id)
    if not s4:
        check("X3 a hanging is staged", False)
        return
    walker = _pick("00pj_xw", ev_id, "hang", False, 1)[0]      # NOT drawn by the crowd's die
    _soul(conn, walker, at=town, values=["Just"])
    did = f"deed_pj_{sheriff_case['id']}"
    _set_clock(conn, s4["start"] + 3 * 1440)
    real_guard = pun._live_guard
    pun._live_guard = lambda: (set(), {walker: town, pid: town} if pid else {walker: town})   # the running game's street
    try:
        pun.fire_due_executions(conn, s4["start"] + 3 * 1440, blocked=set(), locations=None)
    finally:
        pun._live_guard = real_guard
    check("X3 a rope done three days late: whoever stands on the street NOW did not see it",
          _knows(conn, walker, did) != "saw", str(_knows(conn, walker, did)))
    _soul(conn, "pj_x_red2", at=town)
    case5 = _case(conn, "pj_x5", "murder", "pj_x_red2", county, victim="pj_x_eye", accuser="pj_x_eye",
                  court="shire", state="bound_over")
    at5 = (_today_ord(conn) + 110) * 1440 + jm.SHIRE_HOUR * 60
    _set_clock(conn, at5)
    je.apply_doom(conn, case5, "hang", by="shire", at_abs=at5)
    ev5 = pun.exec_event_id(case5["id"])
    s5 = pj.get(conn, ev5)
    w5 = _pick("00pj_xw5", ev5, "hang", False, 1)[0]
    _soul(conn, w5, at=town, values=["Just"])
    _set_clock(conn, s5["start"] + 5)
    pun.fire_due_executions(conn, s5["start"] + 5, blocked=set(), locations={w5: town})
    check("X3 ...while a rope done ON TIME is seen by the street, as before",
          _knows(conn, w5, f"deed_pj_{case5['id']}") == "saw", str(_knows(conn, w5, f"deed_pj_{case5['id']}")))


# ---------------------------------------------------------------------------
# L2. P2.1b: fanned held subjects, stocks posture, apply_truths held branch
# ---------------------------------------------------------------------------

def section_l2(conn, county, town, pid):
    print("\nL2. simultaneous held subjects and apply_truths")
    import math
    from db import presence_payload as pp
    _soul(conn, "pj_l2_thief1", at=town)
    _soul(conn, "pj_l2_thief2", at=town)
    _soul(conn, "pj_l2_flog", at=town, health=80)
    _soul(conn, "pj_l2_eye", at=town)
    base = (_today_ord(conn) + 50) * 1440 + 9 * 60 + 30
    _set_clock(conn, base)
    c1 = _case(conn, "pj_l2_1", "theft", "pj_l2_thief1", county, victim="pj_l2_eye", accuser="pj_l2_eye")
    c2 = _case(conn, "pj_l2_2", "theft", "pj_l2_thief2", county, victim="pj_l2_eye", accuser="pj_l2_eye")
    c3 = _case(conn, "pj_l2_3", "assault", "pj_l2_flog", county, victim="pj_l2_eye", accuser="pj_l2_eye")
    je.apply_doom(conn, c1, "stocks", by="lord", at_abs=base)
    je.apply_doom(conn, c2, "stocks", by="lord", at_abs=base + 1)
    je.apply_doom(conn, c3, "flog", by="lord", at_abs=base + 2)
    s1 = pj.get(conn, f"ev_pj_{c1['id']}")
    check("L2 staged two simultaneous stocks and a lash", bool(s1), str(s1))
    if not s1:
        return
    noon = s1["start"]
    _set_clock(conn, noon)
    pj.fire_due(conn, noon, blocked=set(), locations={})
    m = noon + 10
    plan = _Plan()
    people = [
        {"id": "pj_l2_thief1", "x": 0.0, "z": 0.0, "activity": "At the market"},
        {"id": "pj_l2_thief2", "x": 0.0, "z": 0.0, "activity": "At the market"},
        {"id": "pj_l2_flog", "x": 0.0, "z": 0.0, "activity": "At the market"},
    ]
    pj.dress_street(conn, town, people, plan, m)
    t1, t2, fl = people
    d12 = math.hypot(t1["x"] - t2["x"], t1["z"] - t2["z"])
    check("L2 two held subjects fan out >= 2 m apart with held_spot",
          d12 >= 2.0 and t1.get("held_spot") == [t1["x"], t1["z"]]
          and t2.get("held_spot") == [t2["x"], t2["z"]],
          f"d12={d12:.2f} t1={t1} t2={t2}")
    check("L2 stocks subject has posture seat; flog subject has posture kneel",
          t1.get("posture") == "seat" and t2.get("posture") == "seat"
          and fl.get("posture") == "kneel",
          f"t1={t1.get('posture')} t2={t2.get('posture')} fl={fl.get('posture')}")
    stand_truth = {
        "station_id": None, "asset_id": None, "slot": None, "kind": "stand",
        "posture": "stand", "verb": None, "furniture_name": None,
        "source": "free", "sharing": [], "state": {"phrase": "standing"},
    }
    truths = {p["id"]: dict(stand_truth) for p in people}
    pp.apply_truths(conn, people, truths, pid)
    check("L2 apply_truths keeps stocks posture=seat and pose.kind=seat (no station/pair)",
          t1.get("posture") == "seat" and (t1.get("pose") or {}).get("kind") == "seat"
          and (t1.get("pose") or {}).get("station_id") is None
          and (t1.get("pose") or {}).get("pair") is None, str(t1))
    check("L2 apply_truths keeps flog posture=kneel and pose.kind=kneel (no station/pair)",
          fl.get("posture") == "kneel" and (fl.get("pose") or {}).get("kind") == "kneel"
          and (fl.get("pose") or {}).get("station_id") is None
          and (fl.get("pose") or {}).get("pair") is None, str(fl))
    after = [
        {"id": "pj_l2_thief1", "x": 1.0, "z": 1.0, "activity": "x"},
        {"id": "pj_l2_flog", "x": 2.0, "z": 2.0, "activity": "x"},
    ]
    pj.dress_street(conn, town, after, plan, noon + jm.STOCKS_MIN + 10)
    pp.apply_truths(conn, after, truths, pid)
    check("L2 past hold_hi both read the book again (stand)",
          all("held" not in p and (p.get("pose") or {}).get("kind") == "stand"
              and p.get("posture_line") == "standing" for p in after),
          str(after))


# ---------------------------------------------------------------------------
# P. pillory variant, tiered semicircle dressing, walkout + green LIES_IN, stocks home restore
# ---------------------------------------------------------------------------

def section_p_walkout_catchup(conn, county, town, pid):
    print("\nP. pillory variant & tiered semicircle street dressing")
    import math
    from db import bodies, death_engine, order_engine
    death_engine.ensure_schema(conn)
    bodies.configure(conn)

    # Pillory mapping & no new verb
    for cr in ("false_measure", "forestalling", "smuggling", "cheating", "bribery"):
        check(f"P1 prop_kind_for('stocks', '{cr}') == 'pillory'",
              pj.prop_kind_for("stocks", cr) == "pillory")
    check("P1 theft stays 'stocks'", pj.prop_kind_for("stocks", "theft") == "stocks")
    house_row = _one(conn, "MATCH (s:LocationNode {id: $t})-[:CONTAINS]->(b:LocationNode) "
                           "WHERE b.type = 'Structure' RETURN b.id ORDER BY b.id LIMIT 1",
                     {"t": town})
    house_id = house_row[0] if house_row else town
    _soul(conn, "pj_p_baker", at=house_id)
    _soul(conn, "pj_p_eye", at=town)
    c_fm = _case(conn, "pj_p_fm", "false_measure", "pj_p_baker", county,
                 victim="pj_p_eye", accuser="pj_p_eye")
    check("P1 false_measure offers doom_stocks (no new verb)",
          "doom_stocks" in je.dooms_for(c_fm, conn))
    base = (_today_ord(conn) + 125) * 1440 + 9 * 60 + 30
    _set_clock(conn, base)
    r_fm = je.apply_doom(conn, c_fm, "stocks", by="lord", at_abs=base)
    ev_fm = f"ev_pj_{c_fm['id']}"
    s_fm = pj.get(conn, ev_fm)
    check("P1 staged false_measure spectacle has prop_kind == 'pillory' and staged id on doom",
          r_fm.get("ok") and bool(s_fm) and s_fm["prop_kind"] == "pillory"
          and (je.case_of(conn, c_fm["id"])["detail_obj"].get("doom") or {}).get("staged") == ev_fm,
          str((r_fm, s_fm)))
    cal_p = _cal(conn, pid, s_fm["start"]) if s_fm else []
    check("P1 calendar title names the pillory",
          any("pillory" in e.get("title", "") for e in cal_p), str(cal_p))
    noon_p = s_fm["start"]
    _set_clock(conn, noon_p + 10)
    locs_p = {}
    pj.fire_due(conn, noon_p, blocked=set(), locations=locs_p)
    sched_p = resolve_schedule(conn, "pj_p_baker")
    check("P1 active pillory schedule_subject returns ('pillory', town) -> pillory activity",
          pj.schedule_subject(conn, "pj_p_baker", datetime.date.fromordinal(noon_p // 1440),
                              (noon_p + 10) % 1440) == ("pillory", town)
          and (sched_p or {}).get("activity") == pj.SUBJECT_ACTS["pillory"], str(sched_p))
    plan = _Plan()
    sx, sz = pj.spot(plan)
    crowd_people = [{"id": "pj_p_baker", "x": 0.0, "z": 0.0, "activity": "At the market"}]
    for i in range(25):
        crowd_people.append({"id": f"pj_p_w{i:02d}", "x": 0.0, "z": 0.0,
                             "activity": pj.WATCH_ACTS["stocks"]})
    pj.dress_street(conn, town, crowd_people, plan, noon_p + 10)
    bp = crowd_people[0]
    check("P1 dress_street emits held='pillory', posture='stand', held_spot, pardonable, pardon_case_id",
          bp.get("held") == "pillory" and bp.get("posture") == "stand"
          and bp.get("held_spot") == [sx, sz] and bp.get("pardonable") is True
          and bp.get("pardon_case_id") == c_fm["id"], str(bp))
    dists = [math.hypot(wp["x"] - sx, wp["z"] - sz) for wp in crowd_people[1:]]
    check("P2 25 watchers stand in a tiered semicircle (3.2 <= r <= 9.5m, multiple tiers, facing prop)",
          all(3.19 <= d <= 9.51 for d in dists) and min(dists) < 4.5 and max(dists) > 6.5
          and all(wp.get("face") == [sx, sz] for wp in crowd_people[1:]),
          f"min={min(dists):.2f} max={max(dists):.2f}")

    # Stocks catch-up home restoration (OI-977)
    print("\nP3. stocks catch-up home restoration (OI-977)")
    check("P3 prior_loc saved on spectacle detail",
          (pj.get(conn, ev_fm)["detail"] or {}).get("prior_loc") == house_id,
          str((pj.get(conn, ev_fm)["detail"] or {}).get("prior_loc")))
    locs_p["pj_p_baker"] = town
    pun.release_stocks(conn, noon_p + jm.STOCKS_MIN + 60, locations=locs_p)
    check("P3 catch-up release restores durable LOCATED_IN and live locations[cid] to prior house",
          _where(conn, "pj_p_baker") == house_id and locs_p.get("pj_p_baker") == house_id,
          f"db={_where(conn, 'pj_p_baker')} live={locs_p.get('pj_p_baker')} want={house_id}")

    # Hanging walk-out & green LIES_IN corpse (OI-1067)
    print("\nP4. hanging walk-out & green LIES_IN corpse (OI-1067)")
    room_row = _one(conn, "MATCH (r:LocationNode) WHERE r.type = 'Room' "
                          "RETURN r.id ORDER BY r.id LIMIT 1")
    cell_room = room_row[0] if room_row else house_id
    _soul(conn, "pj_wo_red", at=cell_room)
    conn.execute("MATCH (c:Character {id: 'pj_wo_red'}) SET c.needs_live = true")
    c_wo = _case(conn, "pj_wo", "murder", "pj_wo_red", county, victim="pj_p_eye", accuser="pj_p_eye")
    at_wo = (_today_ord(conn) + 140) * 1440 + 9 * 60 + 30
    _set_clock(conn, at_wo)
    je.apply_doom(conn, c_wo, "hang", by="lord", at_abs=at_wo)
    ev_wo = pun.exec_event_id(c_wo["id"])
    s_wo = pj.get(conn, ev_wo)
    dawn_wo = s_wo["start"]
    check("P4 windows('hang', dawn) has hold=[dawn-20, dawn) and prop linger [dawn-20, dawn+30]",
          pj.HANG_WALKOUT_MIN == 20
          and pj.windows("hang", dawn_wo) == (dawn_wo - 30, dawn_wo + 30, dawn_wo - 20, dawn_wo)
          and s_wo["prop_lo"] == dawn_wo - 20 and s_wo["prop_hi"] == dawn_wo + 30,
          str((pj.windows("hang", dawn_wo), s_wo["prop_lo"], s_wo["prop_hi"])))
    locs_wo = {pid: town, "pj_wo_red": cell_room} if pid else {"pj_wo_red": cell_room}
    check("P4 before walk-out window (dawn - 25): walk-out does not trigger",
          pj.stage_hanging_walkout(conn, dawn_wo - 25, locations=locs_wo) == []
          and _where(conn, "pj_wo_red") == cell_room)
    _set_clock(conn, dawn_wo - 15)
    pun.run_due(conn, dawn_wo - 15, locations=locs_wo)
    s_wo2 = pj.get(conn, ev_wo)
    rec_wo = order_engine.active_order(conn, "pj_wo_red", dawn_wo - 14)
    check("P4 during [dawn-20, dawn): walk-out moves LOCATED_IN + live loc to green, sets hang_walkout order",
          _where(conn, "pj_wo_red") == town and locs_wo.get("pj_wo_red") == town
          and bool(s_wo2["detail"].get("walked_out"))
          and bool(rec_wo) and rec_wo.get("origin") == "hang_walkout",
          f"db={_where(conn, 'pj_wo_red')} live={locs_wo.get('pj_wo_red')} ord={rec_wo}")
    check("P4 schedule_subject returns ('hang', town) during [dawn-20, dawn)",
          pj.schedule_subject(conn, "pj_wo_red", datetime.date.fromordinal(dawn_wo // 1440),
                              (dawn_wo - 10) % 1440) == ("hang", town))
    hang_people = [
        {"id": "pj_wo_red", "x": 0.0, "z": 0.0, "activity": "At the market"},
        {"id": "pj_wo_guard1", "x": 0.0, "z": 0.0, "activity": "On watch"},
    ]
    pj.dress_street(conn, town, hang_people, plan, dawn_wo - 10)
    check("P4 dress_street emits held='hang', posture='stand', pardonable=True, pardon_case_id",
          hang_people[0].get("held") == "hang" and hang_people[0].get("posture") == "stand"
          and hang_people[0].get("held_spot") == [sx, sz]
          and hang_people[0].get("pardonable") is True
          and hang_people[0].get("pardon_case_id") == c_wo["id"]
          and bool(hang_people[1].get("face")), str(hang_people))
    from db.generate_on_demand import ensure_layout_geometry, load_cached_layout
    if not load_cached_layout(town):
        ensure_layout_geometry(conn, town)
    _set_clock(conn, dawn_wo)
    pun.run_due(conn, dawn_wo, locations=locs_wo)
    lies = _rows(conn, "MATCH (c:Character {id: 'pj_wo_red'})-[r:LIES_IN]->(l:LocationNode) "
                       "RETURN l.id, r.state, r.place")
    check("P4 at dawn: fallen LIES_IN corpse is on the green (town), NEVER in the cell",
          bool(lies) and lies[0][0] == town and lies[0][1] == "fallen" and lies[0][0] != cell_room,
          str(lies))
    gspot = pj.spot_for_town(town)
    check("P4 LIES_IN.place matches gallows spot(plan)",
          gspot is not None and bool(lies) and lies[0][2] == f"spot:{gspot[0]:.2f},{gspot[1]:.2f}",
          f"{lies[0][2] if lies else None} vs {gspot}")

    # Multi-day catch-up skips walk-out and still places LIES_IN on green (never in cell)
    _soul(conn, "pj_wo_cu", at=cell_room)
    conn.execute("MATCH (c:Character {id: 'pj_wo_cu'}) SET c.needs_live = true")
    c_cu = _case(conn, "pj_wo_cu", "murder", "pj_wo_cu", county, victim="pj_p_eye", accuser="pj_p_eye")
    at_cu = (_today_ord(conn) + 150) * 1440 + 9 * 60 + 30
    _set_clock(conn, at_cu)
    je.apply_doom(conn, c_cu, "hang", by="lord", at_abs=at_cu)
    ev_cu = pun.exec_event_id(c_cu["id"])
    dawn_cu = pj.get(conn, ev_cu)["start"]
    locs_cu = {pid: town, "pj_wo_cu": cell_room} if pid else {"pj_wo_cu": cell_room}
    check("P4 catch-up (now_min >= dawn) skips walk-out",
          pj.stage_hanging_walkout(conn, dawn_cu + 120, locations=locs_cu) == [])
    pun.fire_due_executions(conn, dawn_cu + 120, blocked=set(), locations=locs_cu)
    lies_cu = _rows(conn, "MATCH (c:Character {id: 'pj_wo_cu'})-[r:LIES_IN]->(l:LocationNode) "
                          "RETURN l.id, r.state")
    check("P4 catch-up execution still places LIES_IN on green, never inside cell, and walked_out stayed unset",
          bool(lies_cu) and lies_cu[0][0] == town and lies_cu[0][0] != cell_room
          and not pj.get(conn, ev_cu)["detail"].get("walked_out"), str(lies_cu))


def main():
    print("=== public justice probe (Living Towns P6) ===" + ("  [NEGATIVE]" if NEGATIVE else ""))
    db = kuzu.Database(world_paths.db_file())
    conn = kuzu.Connection(db)
    try:
        je.configure(conn)
        deeds.configure(conn)
        pun.ensure_schema(conn)
        if NEGATIVE:
            pj.PUBLIC = False
        pid = _one(conn, "MATCH (p:Character) WHERE 'Player' IN p.roles RETURN p.id ORDER BY p.id")
        pid = pid[0] if pid else None
        (county, town), mine = _pick_town(conn, pid)
        check("the world has a county town", bool(town), str(town))
        if not town:
            return
        print(f"  county {county} town {town} (the lord's own: {mine})")
        other = None
        for (cty,) in _rows(conn, "MATCH (c:LocationNode) WHERE c.type = 'County' "
                                  "RETURN c.id ORDER BY c.id"):
            t = pun._town_of(conn, cty)
            if t and t[0] != town:
                other = t[0]
                break
        st = section_sf(conn, county, town, other or town, pid)
        section_l(conn, town, st)
        section_w(conn, county, town, pid)
        section_l2(conn, county, town, pid)
        section_h(conn, county, town, pid, mine)
        section_x(conn, county, town, pid)
        section_p_walkout_catchup(conn, county, town, pid)
    finally:
        pj.PUBLIC = True
        del conn
        db.close()
    print(f"\n=== {PASS} passed, {FAIL} failed ===")
    sys.exit(0 if FAIL == 0 else 1)


if __name__ == "__main__":
    main()
