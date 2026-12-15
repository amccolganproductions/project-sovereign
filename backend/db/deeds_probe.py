"""
deeds_probe.py — the Deed store (Crimes & Punishment C1), through the REAL
entry points on REAL souls of the world copy.

Pins:
  V. VOLUME   — a few staged game days (the drama seeder, the lifecycle pass,
                the doom book's daily pass, every other daily engine
                tick_engine.run_day_passes drives) mint far fewer than
                MAX_DEEDS_PER_DAY deeds a day: a deed for every move would blow it.
  A. KILLS    — death_engine.kill with a killer -> ONE murder deed (victim,
                actor, crime_key murder); a second kill adds nothing; a catch
                + the kill + the murder case converge on ONE id
                (deeds.death_id); old_age / illness record nothing; a duel is
                duel_slaying with no crime; an execution is lawful_kill.
  B. INTIMACY — lifecycle_engine.consummate between a married soul and a third
                -> one deed (married_other, both INVOLVED_IN); between the
                married couple -> none; the same game hour converges; the
                player's conceive() and eyeshot's seers converge on it too;
                handshake.settle: a kiss is tenderness, a hug is nothing.
  C. CATCHES  — sneak_state.catch_sneaker: an identified observer -> a theft
                deed (KNOWS_DEED via 'saw') and a theft CaseNode pointing at
                it; an unidentified one -> 'saw_unknown'; trespass records
                a deed and no case.
  D. CASES    — a case minted with no deed gets deed_case_<id> and the link
                (a replay converges); a settled / doomed case writes the
                punishment and absolved per deeds.outcome_of_doom.
  E. SECRETS  — deeds.is_secret / secrets_of / entries_of for the married-
                other intimacy; a 'moot' knower, or too many knowers, ends it.
  F. KUZU 10  — no Deed / INVOLVED_IN / KNOWS_DEED / CaseNode.deed_id string
                column is NULL after all of the above.
  G. PRUNE    — memory_hygiene.prune_deeds keeps a crime, a cased deed, a
                world-gen deed, a young deed, a deed someone outside knows;
                drops an old, unknown, innocent tenderness.

Runs on a COPY of the world (never the live file), through the runner:
    backend/.venv/Scripts/python.exe backend/db/run_probes.py --probe deeds_probe
"""
import datetime
import json
import os
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.dirname(HERE))

if not os.environ.get("SOVEREIGN_WORLD_DIR"):
    print("REFUSING to run: SOVEREIGN_WORLD_DIR unset — use run_probes.py "
          "(the live world must never be opened by a probe).")
    sys.exit(2)
os.environ.setdefault("SOVEREIGN_NO_LLM", "1")

import kuzu  # noqa: E402

from db import world_paths  # noqa: E402
from db import deeds  # noqa: E402
from db import death_engine as dth  # noqa: E402
from db import drama_engine as de  # noqa: E402
from db import justice_engine as je  # noqa: E402
from db import lifecycle_engine as lc  # noqa: E402
from db import sneak_state as sn  # noqa: E402
from db import eyeshot  # noqa: E402
from db import handshake  # noqa: E402
from db import memory_hygiene as mh  # noqa: E402

PASSED, FAILED = [], []

# The ceiling the user-facing law sets on a deed store that must not become a
# move log: a busy keep minted ~1,500 move rows a day; deeds are a few dozen.
MAX_DEEDS_PER_DAY = 60
VOLUME_DAYS = 10


def check(name, cond, detail=""):
    (PASSED if cond else FAILED).append(name)
    print(("PASS " if cond else "FAIL ") + name
          + (f" — {detail}" if detail and not cond else ""))


def finish():
    print(f"\n{len(PASSED)} passed, {len(FAILED)} failed")
    for f in FAILED:
        print(f"  FAILED: {f}")
    sys.exit(1 if FAILED else 0)


def rows(conn, q, p=None):
    res = conn.execute(q, p or {})
    out = []
    while res.has_next():
        out.append(res.get_next())
    return out


def one(conn, q, p=None):
    r = rows(conn, q, p)
    return r[0] if r else None


def n_of(conn, q, p=None):
    r = one(conn, q, p)
    return int(r[0]) if r else 0


def deeds_with(conn, kind=None, victim=None, both=None):
    """Deed ids matching; `both` = two cids that are both INVOLVED_IN."""
    if both:
        a, b = both
        ids_a = {r[0] for r in rows(
            conn, "MATCH (c:Character {id: $c})-[:INVOLVED_IN]->(d:Deed) "
                  "RETURN d.id", {"c": a})}
        ids_b = {r[0] for r in rows(
            conn, "MATCH (c:Character {id: $c})-[:INVOLVED_IN]->(d:Deed) "
                  "RETURN d.id", {"c": b})}
        ids = ids_a & ids_b
        if kind:
            ids = {i for i in ids if (deeds.get(conn, i) or {}).get("kind")
                   == kind}
        return sorted(ids)
    q = "MATCH (d:Deed) WHERE 1 = 1"
    p = {}
    if kind:
        q += " AND d.kind = $k"
        p["k"] = kind
    if victim:
        q += " AND d.victim_id = $v"
        p["v"] = victim
    return [r[0] for r in rows(conn, q + " RETURN d.id ORDER BY d.id", p)]


def occ_with(conn, a, b):
    """The intimacy OCCURRENCES of a pair (deeds that are acts of an affair);
    the affair's PARENT deed is not one (Past as Deeds D5)."""
    return [i for i in deeds_with(conn, kind="intimacy", both=(a, b))
            if (deeds.get(conn, i) or {}).get("part_of")]


def set_clock(conn, date, minute):
    conn.execute("MATCH (g:GameState) SET g.current_date = $d, "
                 "g.current_time = $t", {"d": date, "t": int(minute)})


def set_time(conn, minute):
    conn.execute("MATCH (g:GameState) SET g.current_time = $t",
                 {"t": int(minute)})


# ---------------------------------------------------------------------------
# V. volume
# ---------------------------------------------------------------------------

def pick_fort(conn):
    from db.schedule_model import build_castle_pools
    best, best_n = None, 0
    for (fid,) in rows(conn, "MATCH (f:LocationNode) WHERE f.type = "
                             "'Fortification' RETURN f.id ORDER BY f.id"):
        n = n_of(conn,
                 "MATCH (f:LocationNode {id: $f})-[:CONTAINS]->"
                 "(b:LocationNode)<-[:LOCATED_IN]-(c:Character) "
                 "WHERE b.type = 'Structure' RETURN count(c)", {"f": fid})
        if n > best_n:
            try:
                ok = build_castle_pools(conn, fid)[0]
            except Exception:
                ok = False
            if ok:
                best, best_n = fid, n
    return best, best_n


def section_volume(conn):
    print("\nV. volume — staged game days")
    fort, staff = pick_fort(conn)
    check("a staffed fort to drive the days", bool(fort))
    d0, m0 = de.game_clock(conn)
    before = n_of(conn, "MATCH (d:Deed) RETURN count(d)")
    ev_before = n_of(conn, "MATCH (e:EventNode) RETURN count(e)")
    mem_before = n_of(conn, "MATCH (m:MemoryNode) RETURN count(m)")
    ran = []
    import tick_engine
    tick_engine._conn = conn
    # the daily engines tick_engine drives, every one cursor-guarded and
    # replay-safe; a failing engine prints "skipped" and is not our subject
    for i in range(1, VOLUME_DAYS + 1):
        day = d0 + datetime.timedelta(days=i)
        set_clock(conn, day, 480)
        try:
            if fort:
                de.ensure_seeded(conn, fort)
        except Exception as exc:
            print(f"  [volume] seeder skipped: {exc}")
        try:
            tick_engine.run_day_passes(day.toordinal(), [])
            ran.append(day)
        except Exception as exc:
            print(f"  [volume] day passes skipped: {exc}")
    set_clock(conn, d0, m0)
    after = n_of(conn, "MATCH (d:Deed) RETURN count(d)")
    made = after - before
    per_day = made / float(VOLUME_DAYS)
    ev_made = n_of(conn, "MATCH (e:EventNode) RETURN count(e)") - ev_before
    mem_made = n_of(conn, "MATCH (m:MemoryNode) RETURN count(m)") - mem_before
    print(f"  [volume] the same days minted {ev_made} events and "
          f"{mem_made} memories (the days were not empty)")
    print(f"  [volume] {made} deeds over {VOLUME_DAYS} staged days "
          f"({per_day:.1f}/day) in fort {fort} ({staff} residents); "
          f"day passes ran for {len(ran)} days")
    check("the daily passes actually ran", len(ran) == VOLUME_DAYS,
          f"{len(ran)} of {VOLUME_DAYS}")
    check("  and the days were not empty (the seeder minted events)",
          ev_made > 0, f"{ev_made} events")
    check(f"deeds per day stay under {MAX_DEEDS_PER_DAY} "
          f"(measured {per_day:.1f}/day)", per_day < MAX_DEEDS_PER_DAY,
          f"{made} in {VOLUME_DAYS} days")
    return d0, m0


# ---------------------------------------------------------------------------
# The cast: real souls of the world copy
# ---------------------------------------------------------------------------

def pick_cast(conn):
    titled = {r[0] for r in rows(
        conn, "MATCH (c:Character)-[:HOLDS_TITLE]->(t:TitleNode) "
              "RETURN DISTINCT c.id")}
    married = set()
    couples = []
    for a, b in rows(conn, "MATCH (a:Character)-[:MARRIED_TO]->"
                           "(b:Character) RETURN a.id, b.id ORDER BY a.id, b.id"):
        married.update((a, b))
        couples.append((a, b))
    pool = []
    for cid, name, noble in rows(
            conn, "MATCH (c:Character) WHERE coalesce(c.is_dead, false) = "
                  "false AND NOT 'Player' IN c.roles AND "
                  "c.dob IS NOT NULL "
                  "RETURN c.id, c.name, coalesce(c.is_noble, false) "
                  # fully-sheeted souls first; a world with few of them
                  # (most of a large realm is placeholder folk) fills the
                  # rest of the cast from the placeholder adults
                  "ORDER BY coalesce(c.is_placeholder, false), c.id"):
        age = deeds.age_now(conn, cid)
        if age is None or not (18 <= age <= 65):
            continue
        pool.append({"id": cid, "name": name, "noble": bool(noble),
                     "age": age})
    by_id = {p["id"]: p for p in pool}
    cast = {}
    # the married couple, both adult (titled or not: only a bed is staged)
    def _adult_alive(cid):
        r = one(conn, "MATCH (c:Character {id: $c}) RETURN "
                      "coalesce(c.is_dead, false), c.roles, "
                      "coalesce(c.is_placeholder, false)", {"c": cid})
        age = deeds.age_now(conn, cid)
        return (bool(r) and not r[0] and "Player" not in (r[1] or [])
                and age is not None and age >= 18, bool(r and r[2]))

    wed = []
    for a, b in couples:
        (oka, pha), (okb, phb) = _adult_alive(a), _adult_alive(b)
        if oka and okb:
            wed.append((pha or phb, a, b))
    if wed:
        wed.sort()      # a couple of non-placeholder souls first
        cast["wed_a"], cast["wed_b"] = wed[0][1], wed[0][2]
    cast.setdefault("wed_a", None)
    cast.setdefault("wed_b", None)
    used = set(cast.values())
    free = [p for p in pool if p["id"] not in married
            and p["id"] not in titled and p["id"] not in used]
    commoners = [p["id"] for p in free if not p["noble"]]
    anyone = [p["id"] for p in free]
    # unmarried, unbound adults: a third lover, two unwed lovers, etc.
    take = iter(anyone)
    names = ["witness", "third", "unwed_1", "unwed_2", "killer", "killer_2",
             "thief", "thief_2", "obs_known", "obs_stranger", "kin_1",
             "outsider_1", "outsider_2", "outsider_3", "outsider_4",
             "outsider_5", "outsider_6"]
    for nm in names:
        cast[nm] = next(take, None)
    if cast.get("witness"):
        # eyeshot.remember_romantic_sight skips placeholder witnesses; on an
        # unplayed world a court may have no free non-placeholder adults left.
        conn.execute("MATCH (c:Character {id: $c}) SET c.is_placeholder = false",
                     {"c": cast["witness"]})
    prior_victims = {r[0] for r in rows(
        conn, "MATCH (d:Deed) WHERE d.victim_id <> '' RETURN DISTINCT d.victim_id")}
    free_commoners = [c for c in commoners if c not in cast.values()]
    clean_victims = [c for c in free_commoners if c not in prior_victims]
    vit = iter(clean_victims + [c for c in free_commoners if c in prior_victims])
    for nm in ("v_slain", "v_chain", "v_old", "v_ill", "v_duel", "v_unknown",
               "v_exec", "v_duel2", "v_pending"):
        cast[nm] = next(vit, None)
    return cast, titled


def pick_room(conn):
    r = one(conn,
            "MATCH (f:LocationNode)-[:CONTAINS]->(s:LocationNode)"
            "-[:CONTAINS]->(r:LocationNode) WHERE f.type = 'Fortification' "
            "AND s.type = 'Structure' AND r.type = 'Room' "
            "RETURN f.id, r.id ORDER BY f.id, r.id")
    return (r[0], r[1]) if r else ("", "")


def clear_acquaintance(conn, a, b):
    for q in ("MATCH (x:Character {id: $a})-[r:KNOWS_NAME]-(y:Character "
              "{id: $b}) DELETE r",):
        try:
            conn.execute(q, {"a": a, "b": b})
        except Exception:
            pass
    try:
        conn.execute("MATCH (x:Character {id: $a})-[r:HAS_MET]->"
                     "(y:Character {id: $b}) DELETE r", {"a": a, "b": b})
        conn.execute("MATCH (x:Character {id: $b})-[r:HAS_MET]->"
                     "(y:Character {id: $a}) DELETE r", {"a": a, "b": b})
    except Exception:
        pass


def make_acquainted(conn, observer, subject, minute):
    clear_acquaintance(conn, observer, subject)
    conn.execute("MATCH (a:Character {id: $a}), (b:Character {id: $b}) "
                 "CREATE (a)-[:KNOWS_NAME {via: 'probe', learned_minute: "
                 "$m}]->(b)", {"a": observer, "b": subject, "m": int(minute)})
    conn.execute("MATCH (a:Character {id: $a}), (b:Character {id: $b}) "
                 "CREATE (a)-[:HAS_MET]->(b)",
                 {"a": observer, "b": subject})


# ---------------------------------------------------------------------------
# A. kills
# ---------------------------------------------------------------------------

def section_kills(conn, cast, fort, room, base):
    print("\nA. kills — death_engine.kill, the catch, the murder case")
    k1, k2 = cast["killer"], cast["killer_2"]
    t = base

    # --- a killing with a killer: one murder deed
    v = cast["v_slain"]
    res = dth.kill(conn, v, "slain", at_minute=t, killer_cid=k1)
    check("kill(slain) with a killer kills", res is not None
          and res.get("dead") == v, str(res))
    did = deeds.death_id(v)
    d = deeds.get(conn, did)
    check("one Deed: murder, victim, crime_key murder, secular forum",
          bool(d) and d["kind"] == "murder" and d["victim_id"] == v
          and d["crime_key"] == "murder" and d["forum"] == "secular"
          and d["severity"] > 0, str(d))
    inv = deeds.involved(conn, did)
    check("INVOLVED_IN: the killer as actor, the dead as victim",
          (k1, "actor") in inv and (v, "victim") in inv, str(inv))
    check("the killer knows it (KNOWS_DEED via did)",
          (k1, "did", False) in deeds.knowers(conn, did),
          str(deeds.knowers(conn, did)))
    check("exactly ONE deed names that victim",
          deeds_with(conn, victim=v) == [did], str(deeds_with(conn, victim=v)))
    again = dth.kill(conn, v, "slain", at_minute=t + 5, killer_cid=k1)
    check("killing the dead again is a no-op and records nothing more",
          again is None and deeds_with(conn, victim=v) == [did])
    check("the same call to record_death converges on the same id",
          deeds.record_death(conn, v, "slain", killer_id=k1, minute=t + 9)
          == did and deeds_with(conn, victim=v) == [did])

    # --- a catch + the kill + the murder case: ONE deed id
    v2 = cast["v_chain"]
    obs = cast["obs_known"]
    make_acquainted(conn, obs, k1, t)
    observer = {"cid": obs, "name": "the watcher", "role_key": None,
                "is_placeholder": False}
    events = []
    ev_id, rec = sn.catch_sneaker(conn, fort, k1, "someone", observer, room,
                                  t + 20, events, kind="slaying",
                                  victim_id=v2)
    did2 = deeds.death_id(v2)
    check("a slaying catch records the victim's death deed under death_id",
          bool(rec) and rec.get("deed_id") == did2
          and deeds.get(conn, did2) is not None, str(rec))
    check("  and the identified witness SAW it",
          (obs, "saw", False) in deeds.knowers(conn, did2),
          str(deeds.knowers(conn, did2)))
    dth.kill(conn, v2, "slain", at_minute=t + 21, killer_cid=k1)
    check("the kill gate after the catch adds no second deed",
          deeds_with(conn, victim=v2) == [did2],
          str(deeds_with(conn, victim=v2)))
    case_id = je.mint_murder_case(conn, f"slain_{v2}_{t}", k1, v2, fort,
                                  t + 22, accuser=obs)
    link = one(conn, "MATCH (k:CaseNode {id: $k}) RETURN k.deed_id",
               {"k": case_id})
    check("the murder case points at the SAME deed",
          bool(link) and link[0] == did2, str(link))
    check("catch + kill + case: still exactly one deed for the victim",
          deeds_with(conn, victim=v2) == [did2]
          and n_of(conn, "MATCH (d:Deed {id: $i}) RETURN count(d)",
                   {"i": did2}) == 1)

    # --- deaths nobody did
    for key, cause in (("v_old", "old_age"), ("v_ill", "illness")):
        w = cast[key]
        r = dth.kill(conn, w, cause, at_minute=t + 30)
        # Past as Deeds D3 (R6): a natural death is now a `death_natural`
        # deed (no victim, no crime, no killer) - the world remembers who
        # died. What it must NEVER be is a killing: no murder / lawful_kill /
        # duel_slaying, no victim edge, no crime key, no case.
        nd = deeds.get(conn, deeds.death_id(w))
        check(f"kill({cause}) kills and records NO killing deed",
              r is not None and deeds_with(conn, victim=w) == []
              and (nd is None or (nd["kind"] == "death_natural"
                                  and not nd["crime_key"]
                                  and not nd["victim_id"])), str(r))

    # --- a duel: an open, consented killing — no crime
    w = cast["v_duel"]
    dth.kill(conn, w, "duel", at_minute=t + 40, killer_cid=k2)
    dd = deeds.get(conn, deeds.death_id(w))
    check("a duel records duel_slaying with NO crime_key and no forum",
          bool(dd) and dd["kind"] == "duel_slaying" and dd["crime_key"] == ""
          and dd["forum"] == "" and dd["victim_id"] == w, str(dd))
    check("  the winner is its actor",
          (k2, "actor") in deeds.involved(conn, deeds.death_id(w)))
    check("  a duel is not shameful, so not a secret",
          not deeds.is_shameful(dd) and not deeds.is_secret(conn, dd))

    # --- the drama duel's own door (lifecycle._safe_kill) carries the winner
    w = cast["v_duel2"]
    lc._safe_kill(conn, w, "duel", t + 45, None, killer_cid=k2)
    d2 = deeds.get(conn, deeds.death_id(w))
    check("the drama duel's _safe_kill door records duel_slaying with the "
          "winner as actor",
          bool(d2) and d2["kind"] == "duel_slaying"
          and (k2, "actor") in deeds.involved(conn, deeds.death_id(w)),
          str(d2))

    # --- a killing held back by the parley guard still names its killer
    w = cast["v_pending"]
    held = dth.kill(conn, w, "slain", at_minute=t + 47, blocked={w},
                    killer_cid=k1)
    check("a parley-guarded killing is queued, not lost",
          bool(held) and held.get("deferred") is True
          and deeds_with(conn, victim=w) == [], str(held))
    dth.process_pending_deaths(conn)
    dp = deeds.get(conn, deeds.death_id(w))
    check("  and when the queue drains, the deed still names the KILLER",
          bool(dp) and dp["kind"] == "murder"
          and (k1, "actor") in deeds.involved(conn, deeds.death_id(w)),
          f"{dp} {deeds.involved(conn, deeds.death_id(w))}")

    # --- an execution is a lawful killing
    w = cast["v_exec"]
    dth.kill(conn, w, "execution", at_minute=t + 50, killer_cid=k2,
             locations={w: room})
    de_ = deeds.get(conn, deeds.death_id(w))
    check("an execution is lawful_kill with no crime",
          bool(de_) and de_["kind"] == "lawful_kill"
          and de_["crime_key"] == "", str(de_))
    check("  the place is where the dead lay, and its fort follows",
          bool(de_) and de_["place_id"] == room and de_["fort_id"] == fort,
          str(de_))

    # --- an unseen slayer: a murder deed with no actor, still one deed
    w = cast["v_unknown"]
    dth.kill(conn, w, "slain", at_minute=t + 60, killer_cid="")
    du = deeds.get(conn, deeds.death_id(w))
    check("a killing with no known killer is still ONE murder deed",
          bool(du) and du["kind"] == "murder"
          and deeds_with(conn, victim=w) == [deeds.death_id(w)], str(du))
    # Beneficiaries (deeds.GLAD_RULES: the heir, the victim's glad rivals -
    # matters epic B4) may ride the deed too; the law here is no ACTOR.
    check("  with a victim and no actor",
          [r for _c, r in deeds.involved(conn, deeds.death_id(w))
           if r not in ("beneficiary", "heir")] == ["victim"],
          str(deeds.involved(conn, deeds.death_id(w))))


# ---------------------------------------------------------------------------
# B. intimacy
# ---------------------------------------------------------------------------

def section_intimacy(conn, cast, fort, room, day0):
    print("\nB. intimacy — consummate, conceive, the seers, settle")
    a, b, x = cast["wed_a"], cast["wed_b"], cast["third"]
    check("a married couple and a third soul were found",
          all((a, b, x)), f"{a} {b} {x}")
    if not all((a, b, x)):
        return
    hour = 14 * 60          # awake: a sleeper is no seer
    set_clock(conn, day0, hour)
    now = de.now_abs(conn)

    # married soul + a third soul
    lc.consummate(conn, a, x, "probe|affair", p=0.0, place_id=room)
    ids = occ_with(conn, a, x)
    check("consummate(married, third) records ONE intimacy deed (an occurrence)",
          len(ids) == 1, str(ids))
    check("  ...of an AFFAIR parent minted by that first act (Past as Deeds D5)",
          bool(ids) and bool((deeds.get(conn, ids[0]) or {}).get("part_of")),
          str(ids))
    if not ids:
        return
    iid = ids[0]
    d = deeds.get(conn, iid)
    # the crime_key is the county faith's law (deeds.law_of): a strict faith
    # names the adultery at once, a pagan one names none - so the check is
    # that the deed carries exactly what that county's law says, not a fixed ''
    want_crime = deeds.law_of(conn, "intimacy", d["facts"],
                              d.get("county_id") or "", doers=[a, x])[0]
    check("  with the fact married_other, at the room, the crime_key its county's law names",
          "married_other" in d["facts"] and d["place_id"] == room
          and d["crime_key"] == want_crime, f"want {want_crime!r}: {d}")
    inv = dict(deeds.involved(conn, iid))
    check("  both souls INVOLVED_IN (actor and partner)",
          inv.get(a) == "actor" and inv.get(x) == "partner", str(inv))
    check("  both know it (did)",
          {(c, v) for c, v, _p in deeds.knowers(conn, iid)}
          >= {(a, "did"), (x, "did")})

    lc.consummate(conn, x, a, "probe|affair-again", p=0.0, place_id=room)
    check("the same pair in the same game hour converges (either order)",
          occ_with(conn, a, x) == [iid])
    set_time(conn, hour + 30)
    lc.consummate(conn, a, x, "probe|affair-half-hour", p=0.0, place_id=room)
    check("  and half an hour on is still the same hour",
          occ_with(conn, a, x) == [iid])
    set_time(conn, hour + 120)
    lc.consummate(conn, a, x, "probe|affair-later", p=0.0, place_id=room)
    check("  two hours on is a new deed",
          len(occ_with(conn, a, x)) == 2)

    # the married couple: openly bound, no deed
    set_time(conn, hour)
    lc.consummate(conn, a, b, "probe|marriage-bed", p=0.0, place_id=room)
    # (an INTIMACY deed: the couple's own birth / wedding deeds, minted by the
    # staged days' lifecycle pass since Past as Deeds D3, are not a bed's)
    check("consummate(married couple) records NO intimacy deed",
          deeds_with(conn, kind="intimacy", both=(a, b)) == []
          and deeds_with(conn, kind="tenderness", both=(a, b)) == [],
          str(deeds_with(conn, both=(a, b))))

    # the seers' record: eyeshot converges on the pair's deed in that hour
    w = cast["witness"]
    make_acquainted(conn, w, a, now)
    make_acquainted(conn, w, x, now)
    set_time(conn, hour)
    now = de.now_abs(conn)
    M = type("M", (), {})()
    locs = {a: room, x: room, w: room}
    try:
        wrote = eyeshot.remember_romantic_sight(
            conn, M, room, a, x, "be_intimate", locs, now)
    except Exception as exc:
        wrote = f"raised {exc}"
    got = occ_with(conn, a, x)
    seers = [c for c, v, _p in deeds.knowers(conn, iid) if v == "saw"]
    print(f"  [eyeshot] wrote={wrote} deeds={len(got)} seers={seers}")
    check("remember_romantic_sight wrote a memory for the seer",
          isinstance(wrote, int) and wrote >= 1, str(wrote))
    check("  the sight converges on the pair's hour deed (no third deed)",
          iid in got and len(got) == 2, str(got))
    check("  and the seer KNOWS_DEED it via saw", w in seers, str(seers))

    # the player's conceive() lane
    pid = one(conn, "MATCH (c:Character) WHERE 'Player' IN c.roles "
                    "RETURN c.id ORDER BY c.id")[0]
    u1 = cast["unwed_1"]
    set_time(conn, 10 * 60)
    now = de.now_abs(conn)
    handshake.conceive(conn, pid, u1, now, pid, set(), tag="probe")
    pl = occ_with(conn, pid, u1)
    check("handshake.conceive (the player's lane) records one deed",
          len(pl) == 1, str(pl))
    pd = deeds.get(conn, pl[0]) if pl else None
    check("  an unwed full intimacy: fact unwed, shameful to the strict",
          bool(pd) and "unwed" in pd["facts"] and deeds.is_shameful(pd),
          str(pd))
    handshake.conceive(conn, pid, u1, now + 10, pid, set(), tag="probe")
    check("  a second roll the same hour converges",
          occ_with(conn, pid, u1) == pl)

    # settle(): a lover's tenderness is a deed, a hug is nothing
    u2 = cast["unwed_2"]
    names = {c: (one(conn, "MATCH (c:Character {id: $c}) RETURN c.name",
                     {"c": c}) or [c])[0] for c in (u1, u2)}
    set_time(conn, 11 * 60)
    now = de.now_abs(conn)
    locs2 = {u1: room, u2: room}
    off = {"id": u1, "name": names[u1], "roles": []}
    ans = {"id": u2, "name": names[u2], "roles": []}
    out = handshake.settle(conn, "kiss", off, ans, True, now,
                           locations=locs2, tag="probe")
    kd = deeds_with(conn, kind="tenderness", both=(u1, u2))
    check("handshake.settle(kiss) records ONE tenderness deed",
          len(kd) == 1, f"{kd} out={out}")
    kdd = deeds.get(conn, kd[0]) if kd else None
    check("  tenderness between the unwed is not shameful and not a secret",
          bool(kdd) and "unwed" in kdd["facts"]
          and not deeds.is_shameful(kdd)
          and not deeds.is_secret(conn, kdd), str(kdd))
    before = n_of(conn, "MATCH (d:Deed) RETURN count(d)")
    handshake.settle(conn, "hug", off, ans, True, now + 70,
                     locations=locs2, tag="probe")
    check("handshake.settle(hug) records NO deed",
          n_of(conn, "MATCH (d:Deed) RETURN count(d)") == before)
    return iid


# ---------------------------------------------------------------------------
# C. catches
# ---------------------------------------------------------------------------

def section_catches(conn, cast, fort, room, base):
    print("\nC. catches — catch_sneaker")
    thief, o_known, o_stranger = (cast["thief"], cast["obs_known"],
                                  cast["obs_stranger"])
    t = base
    make_acquainted(conn, o_known, thief, t)
    clear_acquaintance(conn, o_stranger, thief)
    obs1 = {"cid": o_known, "name": "the known", "role_key": None,
            "is_placeholder": False}
    obs2 = {"cid": o_stranger, "name": "the stranger", "role_key": None,
            "is_placeholder": False}

    ev1, rec1 = sn.catch_sneaker(conn, fort, thief, "the thief", obs1, room,
                                 t, [], kind="stealing", room_level="lit")
    did = (rec1 or {}).get("deed_id") or ""
    d = deeds.get(conn, did) if did else None
    check("a seen theft (identified observer) records a theft deed",
          bool(d) and d["kind"] == "theft" and d["crime_key"] == "theft"
          and d["place_id"] == room, str(rec1))
    kn = deeds.knowers(conn, did)
    check("  the witness KNOWS_DEED via saw, the thief via did",
          (o_known, "saw", False) in kn and (thief, "did", False) in kn,
          str(kn))
    cid = f"case_{ev1}"
    link = one(conn, "MATCH (k:CaseNode {id: $k}) RETURN k.crime, "
                     "k.accused_id, k.deed_id", {"k": cid})
    check("  a theft CaseNode exists whose deed_id is that deed",
          bool(link) and link[0] == "theft" and link[1] == thief
          and link[2] == did, str(link))

    ev2, rec2 = sn.catch_sneaker(conn, fort, thief, "the thief", obs2, room,
                                 t + 90, [], kind="stealing")
    did2 = (rec2 or {}).get("deed_id") or ""
    kn2 = deeds.knowers(conn, did2)
    via2 = {c: v for c, v, _p in kn2}
    check("an unidentified observer records the theft and learns via "
          "saw_unknown (never saw)",
          bool(did2) and via2.get(o_stranger) == "saw_unknown"
          and "saw" not in {v for c, v, _p in kn2 if c == o_stranger},
          str(kn2))
    link2 = one(conn, "MATCH (k:CaseNode {id: $k}) RETURN k.accused_id, "
                      "k.state, k.deed_id", {"k": f"case_{ev2}"})
    check("  and its case is against nobody (moot) but still linked",
          bool(link2) and link2[0] == "" and link2[1] == "moot"
          and link2[2] == did2, str(link2))
    seen_by = deeds.seen_by(conn, did2)
    check("  seen_by does not list the unrecognised watcher",
          o_stranger not in seen_by, str(seen_by))

    ev3, rec3 = sn.catch_sneaker(conn, fort, thief, "the thief", obs1, room,
                                 t + 200, [], kind="cheating")
    d3 = deeds.get(conn, (rec3 or {}).get("deed_id") or "")
    check("a caught cheat records a cheating deed under the theft crime",
          bool(d3) and d3["kind"] == "cheating"
          and d3["crime_key"] == "theft", str(d3))

    ev4, rec4 = sn.catch_sneaker(conn, fort, thief, "the thief", obs1, room,
                                 t + 300, [], kind="trespass")
    d4 = deeds.get(conn, (rec4 or {}).get("deed_id") or "")
    # Crimes & Punishment C4 (the user, 2026-10-10): trespass IS a crime —
    # when PRESSED. The catch records the deed under the law's name but
    # mints no case; a witness's press would.
    check("a caught trespass records a trespass deed, crime_key trespass",
          bool(d4) and d4["kind"] == "trespass"
          and d4["crime_key"] == "trespass", str(rec4))
    check("  and mints no case",
          n_of(conn, "MATCH (k:CaseNode {event_id: $e}) RETURN count(k)",
               {"e": ev4}) == 0)

    ev5, rec5 = sn.catch_sneaker(conn, fort, thief, "the thief", obs1, room,
                                 t + 400, [], kind="sneaking")
    check("a caught SNEAKING (no crime, no theft) records no deed",
          (rec5 or {}).get("deed_id", "") == "")


# ---------------------------------------------------------------------------
# D. cases with no deed, and the doom written back
# ---------------------------------------------------------------------------

def fresh_gold(conn, cid, gold):
    conn.execute("MATCH (c:Character {id: $c}) SET c.gold = $g",
                 {"c": cid, "g": int(gold)})
    # (cases C2b-2: a soul's strongbox answers a fine too, so "he has `gold`" means an empty box as well)
    from db import strongbox
    b = strongbox.read_box(conn, cid)
    if b and int(b.get("coin") or 0) > 0:
        b["coin"] = 0
        conn.execute("MATCH (i:ItemNode {id: $i}) SET i.blob = $b",
                     {"i": strongbox.box_id(cid), "b": json.dumps(b)})


def section_cases(conn, cast, fort, base):
    print("\nD. cases — a deed for every case, the doom written back")
    t2, victim = cast["thief_2"], cast["kin_1"]
    day = base // 1440
    cid = je.mint_case(conn, "ev_probe_embezzle", "embezzlement",
                       accused_id=t2, victim_id=victim, fort_id=fort,
                       minted_minute=base, court="hall", state="accused")
    want = f"deed_{cid}"
    row = one(conn, "MATCH (k:CaseNode {id: $k}) RETURN k.deed_id", {"k": cid})
    d = deeds.get(conn, want)
    check("a case minted with no deed gets deed_case_<id> and the link",
          want == "deed_case_ev_probe_embezzle" and bool(row)
          and row[0] == want and bool(d), f"{row} {d}")
    check("  the deed is the case's wrong: embezzlement by the accused",
          bool(d) and d["kind"] == "embezzlement"
          and d["crime_key"] == "embezzlement" and d["victim_id"] == victim
          and (t2, "actor") in deeds.involved(conn, want), str(d))
    je.mint_case(conn, "ev_probe_embezzle", "embezzlement", accused_id=t2,
                 victim_id=victim, fort_id=fort, minted_minute=base)
    check("  a replayed mint converges (one case, one deed)",
          n_of(conn, "MATCH (d:Deed {id: $i}) RETURN count(d)", {"i": want})
          == 1 and n_of(conn, "MATCH (k:CaseNode {id: $k}) RETURN count(k)",
                        {"k": cid}) == 1)
    check("  a fresh deed has no punishment and is not absolved",
          d["punishment"] == "" and d["absolved"] is False)

    # the lord's doom, paid in full -> absolved by 'doom'
    fresh_gold(conn, t2, 100000)
    res = je.apply_doom(conn, cid, "wite", by="lord", at_abs=base + 1440)
    d = deeds.get(conn, want)
    check("a wite paid in full writes punishment 'wite', absolved by doom",
          res.get("ok") is True and d["punishment"] == "wite"
          and d["absolved"] is True and d["absolved_by"] == "doom",
          f"{res} {d}")

    # a doom the purse cannot meet -> not absolved
    c2 = je.mint_case(conn, "ev_probe_theft_poor", "theft", accused_id=t2,
                      victim_id=victim, fort_id=fort, minted_minute=base,
                      court="hall", state="accused")
    fresh_gold(conn, t2, 0)
    je.apply_doom(conn, c2, "bot", by="lord", at_abs=base + 1440)
    d2 = deeds.get(conn, f"deed_{c2}")
    check("a bot the purse cannot meet is punished but NOT absolved",
          d2["punishment"] == "bot" and d2["absolved"] is False
          and d2["absolved_by"] == "", str(d2))

    # a pardon
    c3 = je.mint_case(conn, "ev_probe_theft_pardon", "theft", accused_id=t2,
                      victim_id=victim, fort_id=fort, minted_minute=base,
                      court="hall", state="accused")
    je.apply_doom(conn, c3, "pardon", by="lord", at_abs=base + 1440)
    d3 = deeds.get(conn, f"deed_{c3}")
    check("a pardon is absolved by 'pardon'",
          d3["punishment"] == "pardon" and d3["absolved"] is True
          and d3["absolved_by"] == "pardon", str(d3))

    # a gaol term is punished, not absolved (the release writes that)
    c4 = je.mint_case(conn, "ev_probe_theft_gaol", "theft", accused_id=t2,
                      victim_id=victim, fort_id=fort, minted_minute=base,
                      court="hall", state="accused")
    je.apply_doom(conn, c4, "gaol", by="lord", at_abs=base + 1440)
    d4 = deeds.get(conn, f"deed_{c4}")
    check("a gaol doom is written as punishment 'gaol', not yet absolved",
          d4["punishment"] == "gaol" and d4["absolved"] is False, str(d4))

    # the court of the hundred/shire: _settle
    c5 = je.mint_case(conn, "ev_probe_theft_hundred", "theft", accused_id=t2,
                      victim_id=victim, fort_id=fort, minted_minute=base,
                      state="bound_over")
    je._settle(conn, je.case_of(conn, c5), "pardon", day + 1)
    d5 = deeds.get(conn, f"deed_{c5}")
    check("_settle(pardon) writes the outcome onto the deed",
          d5["punishment"] == "pardon" and d5["absolved"] is True, str(d5))
    c6 = je.mint_case(conn, "ev_probe_theft_hundred_gaol", "theft",
                      accused_id=t2, victim_id=victim, fort_id=fort,
                      minted_minute=base, state="bound_over")
    je._settle(conn, je.case_of(conn, c6), "guilty_wergild", day + 1,
               extra={"owed": 300, "days": 0})
    d6 = deeds.get(conn, f"deed_{c6}")
    check("_settle with a debt owing: punished, not absolved",
          d6["punishment"] == "guilty_wergild" and d6["absolved"] is False,
          str(d6))

    # a murder case: the shire pays out wergild -> the death deed is settled
    v = cast["v_chain"]
    mc = f"case_slain_{v}_{base}"
    d_ = deeds.get(conn, deeds.death_id(v))
    check("(the murder case from section A still points at the death deed)",
          bool(d_) and n_of(conn, "MATCH (k:CaseNode) WHERE k.deed_id = $d "
                                   "RETURN count(k)", {"d": d_["id"]}) >= 1)


# ---------------------------------------------------------------------------
# E. secrets
# ---------------------------------------------------------------------------

def section_secrets(conn, cast, iid):
    print("\nE. secrets — is_secret / secrets_of / entries_of")
    a, x = cast["wed_a"], cast["third"]
    if not iid:
        check("a married-other intimacy deed to test", False)
        return
    # Past as Deeds D5: iid is an OCCURRENCE; the secret is the AFFAIR it is part of
    iid = (deeds.get(conn, iid) or {}).get("part_of") or iid
    d = deeds.get(conn, iid)
    check("a married-other intimacy is shameful", deeds.is_shameful(d))
    check("  and, known to nobody outside, a SECRET", deeds.is_secret(conn, d))
    check("  it is among secrets_of the married soul",
          iid in [s["id"] for s in deeds.secrets_of(conn, a)])
    check("  and among secrets_of the lover (partner)",
          iid in [s["id"] for s in deeds.secrets_of(conn, x)])
    entries = deeds.entries_of(conn, a)
    mine = [e for e in entries if e.get("deed_id") == iid]
    check("  entries_of renders its line in secret_store's shape",
          len(mine) == 1 and mine[0]["text"].startswith("I have")
          and mine[0]["with"] == x and "kind" in mine[0]
          and "known_to" in mine[0], str(mine))
    # a seer outside: still a secret (few know it)
    w = cast["witness"]
    deeds.learn(conn, w, iid, "saw", 0)
    check("  one outsider knowing it is still a secret",
          deeds.is_secret(conn, deeds.get(conn, iid)))
    # a moot reading makes it public
    k = cast["kin_1"]
    deeds.learn(conn, k, iid, "moot", 0)
    check("a 'moot' knower makes it NOT a secret",
          not deeds.is_secret(conn, deeds.get(conn, iid)))
    check("  and it drops out of secrets_of",
          iid not in [s["id"] for s in deeds.secrets_of(conn, a)])
    # too many outsiders makes it not a secret
    probe_d = deeds.record(conn, "intimacy", a, partner_ids=[x],
                           minute=7, facts=["married_other"],
                           deed_id="deed_probe_crowd")
    outsiders = [cast[f"outsider_{i}"] for i in range(1, 7)]
    for o in outsiders[:deeds.SECRET_MAX_KNOWERS]:
        deeds.learn(conn, o, probe_d, "told", 8)
    at_cap = deeds.is_secret(conn, deeds.get(conn, probe_d))
    deeds.learn(conn, outsiders[deeds.SECRET_MAX_KNOWERS], probe_d, "told", 9)
    over = deeds.is_secret(conn, deeds.get(conn, probe_d))
    check(f"{deeds.SECRET_MAX_KNOWERS} outsiders: still a secret; one more: "
          "not", at_cap and not over, f"at_cap={at_cap} over={over}")
    # a world-gen concealment round-trips through write_entries/entries_of
    c = cast["outsider_6"]
    n = deeds.write_entries(conn, c, [{"text": "I keep a hidden faith.",
                                       "kind": "probe_token", "with": None,
                                       "since": "1060", "known_to": []}])
    ents = deeds.entries_of(conn, c)
    check("a world-gen secret written by write_entries reads back by "
          "entries_of", n == 1 and len(ents) == 1
          and ents[0]["text"] == "I keep a hidden faith."
          and ents[0]["kind"] == "probe_token", str(ents))
    wd = deeds.get(conn, ents[0]["deed_id"]) if ents else None
    check("  and is a worldgen / ongoing concealment deed",
          bool(wd) and wd["origin"] == "worldgen" and wd["ongoing"]
          and wd["kind"] == "concealment", str(wd))


# ---------------------------------------------------------------------------
# F. Kuzu law 10
# ---------------------------------------------------------------------------

DEED_STRINGS = ("id", "kind", "place_id", "fort_id", "county_id",
                "crime_key", "forum", "victim_id", "facts", "ref_id",
                "punishment", "absolved_by", "origin", "text", "since_text")


def section_null(conn):
    print("\nF. Kuzu law 10 — no NULL string column")
    total = n_of(conn, "MATCH (d:Deed) RETURN count(d)")
    check("there are deeds to scan", total > 5, str(total))
    bad = []
    for col in DEED_STRINGS:
        n = n_of(conn, f"MATCH (d:Deed) WHERE d.{col} IS NULL RETURN count(d)")
        if n:
            bad.append(f"Deed.{col}={n}")
    for col in ("role", "text"):
        n = n_of(conn, f"MATCH ()-[r:INVOLVED_IN]->() WHERE r.{col} IS NULL "
                       "RETURN count(r)")
        if n:
            bad.append(f"INVOLVED_IN.{col}={n}")
    n = n_of(conn, "MATCH ()-[r:KNOWS_DEED]->() WHERE r.via IS NULL "
                   "RETURN count(r)")
    if n:
        bad.append(f"KNOWS_DEED.via={n}")
    n = n_of(conn, "MATCH (k:CaseNode) WHERE k.deed_id IS NULL "
                   "RETURN count(k)")
    if n:
        bad.append(f"CaseNode.deed_id={n}")
    check("no Deed / INVOLVED_IN / KNOWS_DEED / CaseNode.deed_id string "
          "column is NULL", not bad, ", ".join(bad))
    empty = n_of(conn, "MATCH (d:Deed) WHERE d.id = '' RETURN count(d)")
    check("no deed has an empty id", empty == 0)
    # relations never dangle: every KNOWS_DEED/INVOLVED_IN has a live endpoint
    # (DETACH DELETE is the only deleter) — and a cased deed exists
    orphans = [r[0] for r in rows(
        conn, "MATCH (k:CaseNode) WHERE k.deed_id <> '' RETURN k.deed_id")]
    present = {r[0] for r in rows(conn, "MATCH (d:Deed) RETURN d.id")}
    missing = sorted(set(orphans) - present)
    check("every CaseNode.deed_id names a Deed that exists", not missing,
          str(missing[:5]))


# ---------------------------------------------------------------------------
# G. prune
# ---------------------------------------------------------------------------

def section_prune(conn, cast):
    print("\nG. prune — memory_hygiene.prune_deeds")
    a, x = cast["unwed_1"], cast["unwed_2"]
    o = cast["outsider_1"]
    today = de.now_abs(conn)
    old = today - 100 * 1440
    young = today - 5 * 1440
    mk = {}

    def rec(tag, kind, **kw):
        mk[tag] = deeds.record(conn, kind, a, partner_ids=[x], minute=old,
                               deed_id=f"deed_probe_prune_{tag}", **kw)
        return mk[tag]

    rec("tender", "tenderness", facts=["unwed"])            # the one to drop
    rec("tender_young", "tenderness", facts=["unwed"])
    conn.execute("MATCH (d:Deed {id: 'deed_probe_prune_tender_young'}) "
                 "SET d.minute = $m", {"m": young})
    rec("tender_known", "tenderness", facts=["unwed"])      # an outsider knows
    deeds.learn(conn, o, mk["tender_known"], "saw", old)
    rec("tender_cased", "tenderness", facts=["unwed"])      # a case points at it
    conn.execute("CREATE (k:CaseNode {id: 'case_probe_prune', state: "
                 "'settled', crime: 'theft', accused_id: '', accuser_id: '', "
                 "victim_id: '', fort_id: '', county_id: '', court: 'hall', "
                 "event_id: 'ev_probe_prune', minted_minute: 0, day: 0, "
                 "detail: '{}', deed_id: 'deed_probe_prune_tender_cased'})")
    rec("tender_worldgen", "tenderness", facts=["unwed"], origin="worldgen")
    rec("theft", "theft")                                    # a crime
    rec("married", "intimacy", facts=["married_other"])      # shameful, no crime
    rec("kin", "intimacy", facts=["kin"])                    # shameful
    pruned_for = mh.prune_deeds(conn, today)
    have = lambda tag: deeds.get(conn, f"deed_probe_prune_{tag}") is not None
    check("prune drops an old, unknown, innocent tenderness",
          not have("tender"))
    check("prune keeps a crime (crime_key set)", have("theft"))
    check("prune keeps a shameful intimacy (married_other)", have("married"))
    check("prune keeps a shameful intimacy (kin)", have("kin"))
    check("prune keeps a young tenderness", have("tender_young"))
    check("prune keeps a deed an outsider knows", have("tender_known"))
    check("prune keeps a deed a CaseNode points at", have("tender_cased"))
    check("prune keeps a world-gen deed", have("tender_worldgen"))
    check("prune reports how many it dropped", pruned_for == 1,
          f"returned {pruned_for}")
    left = n_of(conn, "MATCH (c:Character)-[r:INVOLVED_IN]->"
                      "(d:Deed {id: 'deed_probe_prune_tender'}) RETURN count(r)")
    left += n_of(conn, "MATCH (c:Character)-[r:KNOWS_DEED]->"
                       "(d:Deed {id: 'deed_probe_prune_tender'}) RETURN count(r)")
    check("  the dropped deed's edges went with it (DETACH DELETE)", left == 0)
    check("a second prune is a no-op", mh.prune_deeds(conn, today) == 0)
    # world's own deeds: nothing the prune keeps is lost
    check("prune_deeds takes keep_days", mh.prune_deeds(conn, today,
                                                         keep_days=5000) == 0)


# ---------------------------------------------------------------------------

def main():
    print("=== deeds probe (Crimes & Punishment C1) ===")
    db = kuzu.Database(world_paths.db_file())
    conn = kuzu.Connection(db)
    try:
        je.configure(conn)
        de.ensure_schema(conn)
        deeds.configure(conn)
        d0, m0 = section_volume(conn)

        cast, _titled = pick_cast(conn)
        missing = [k for k, v in cast.items() if not v]
        check("the cast of real souls was found", not missing, str(missing))
        fort, room = pick_room(conn)
        check("a real room to stage the deeds in", bool(room))
        if missing or not room:
            finish()
        set_clock(conn, d0, 9 * 60)
        base = de.now_abs(conn)
        section_kills(conn, cast, fort, room, base)
        iid = section_intimacy(conn, cast, fort, room, d0)
        set_clock(conn, d0, 9 * 60)
        base = de.now_abs(conn) + 3 * 60
        section_catches(conn, cast, fort, room, base)
        section_cases(conn, cast, fort, base)
        section_secrets(conn, cast, iid)
        section_prune(conn, cast)
        section_null(conn)
    finally:
        del conn
        db.close()
    finish()


if __name__ == "__main__":
    main()
