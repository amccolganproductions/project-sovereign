"""
life_deeds_probe.py - Past as Deeds D3: LIVE MINTING AT THE SEAMS (db/life_deeds.py).
Offline, through the REAL entry points on REAL souls of the world copy:
    backend/.venv/Scripts/python.exe backend/db/run_probes.py --probe life_deeds_probe

  A  DEATHS     a natural death (old age) mints ONE death_natural with a place
                and household knowers; the mint moves no regard; a ruler's death
                mints succession (+ investiture) after its COMMIT
  B  BIRTHS     a forced stillbirth mints NO Character, clears the pregnancy and
                mints a private stillbirth; a bastard's birth deed omits the
                father (a married couple's names him); a forced miscarriage
                clears the pregnancy and mints a private miscarriage
  C  WEDDINGS   betroth/wed mint ONE betrothal and ONE wedding (live flag only);
                the wedding_rite resolve adds knowers and end_minute, no second
                wedding; world-gen's default mints nothing; the pair's open
                affair closes silently
  D  RITES      feast_rite / holy_service mint nothing, feast_revel one feast;
                baptism_rite a naming; funeral_beat a funeral; all idempotent
  E  TITLES     a peace that moves a title mints ONE title_transfer after commit
                and the stored war detail carries no descriptor
  F  ALLIANCES  consent(deed=True) mints alliance_formed (default: nothing);
                _record_broken mints alliance_broken and closes the formed deed
  G  AFFAIRS    lovers.break_up closes the parent affair (ongoing false,
                end_minute set) and mints ONE affair_ended; an occurrence
                (part_of set) is no parent
  H  SPAN       four hunt beats mint ONE hunt deed
  I  KUZU 10    no string column of any Deed is NULL
"""
import datetime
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

from db import world_paths  # noqa: E402
from db import deeds  # noqa: E402
from db import death_engine as dth  # noqa: E402
from db import drama_engine as de  # noqa: E402
from db import justice_engine as je  # noqa: E402
from db import lifecycle_engine as lc  # noqa: E402
from db import life_deeds as ld  # noqa: E402
from db import religion_mechanics as rm  # noqa: E402

PASSED, FAILED = [], []


def check(name, cond, detail=""):
    (PASSED if cond else FAILED).append(name)
    print(("PASS " if cond else "FAIL ") + name
          + (f" - {detail}" if detail and not cond else ""))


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


def kind_ids(conn, kind):
    return [r[0] for r in rows(conn, "MATCH (d:Deed) WHERE d.kind = $k "
                                     "RETURN d.id ORDER BY d.id", {"k": kind})]


def deeds_of_pair(conn, kind, a, b):
    ia = {r[0] for r in rows(conn, "MATCH (c:Character {id: $c})-[:INVOLVED_IN]"
                                   "->(d:Deed) WHERE d.kind = $k RETURN d.id",
                             {"c": a, "k": kind})}
    ib = {r[0] for r in rows(conn, "MATCH (c:Character {id: $c})-[:INVOLVED_IN]"
                                   "->(d:Deed) WHERE d.kind = $k RETURN d.id",
                             {"c": b, "k": kind})}
    return sorted(ia & ib)


def roles_of(conn, did):
    return {c: r for c, r in deeds.involved(conn, did)}


def knows(conn, cid, did):
    return bool(one(conn, "MATCH (c:Character {id: $c})-[:KNOWS_DEED]->"
                          "(d:Deed {id: $d}) RETURN c.id", {"c": cid, "d": did}))


def knows_or_told(conn, cid, did):
    """W8a (The Word): a lord away from a family milestone is not taught it at
    mint - his steward's word carries it. He KNOWS it, or a queued word
    record names the deed (EventNode detail.word.deed_id)."""
    if knows(conn, cid, did):
        return True
    for (det_s,) in rows(conn, "MATCH (e:EventNode) WHERE e.type IN "
                               "['word', 'life_event'] RETURN e.detail"):
        try:
            w = (json.loads(det_s or "{}") or {}).get("word") or {}
        except (TypeError, ValueError):
            continue
        if w.get("deed_id") == did:
            return True
    return False


def regard_sum(conn):
    tot = 0
    for t in ("OPINION_OF", "TRUST_OF", "FEAR_OF"):
        try:
            tot += n_of(conn, f"MATCH ()-[r:{t}]->() RETURN coalesce(sum(r.score), 0)")
        except Exception:
            pass
    return tot


def end_of(conn, did):
    r = one(conn, "MATCH (d:Deed {id: $d}) RETURN d.end_minute", {"d": did})
    return int(r[0] or 0) if r else 0


def player_id(conn):
    r = one(conn, "MATCH (p:Character) WHERE 'Player' IN p.roles "
                  "RETURN p.id ORDER BY p.id")
    return r[0] if r else ""


# ---------------------------------------------------------------------------
# the cast
# ---------------------------------------------------------------------------

def free_adults(conn):
    pid = player_id(conn)
    titled = {r[0] for r in rows(conn, "MATCH (c:Character)-[:HOLDS_TITLE]->"
                                       "(:TitleNode) RETURN DISTINCT c.id")}
    bound = set()
    for q in ("MATCH (a:Character)-[:MARRIED_TO]-(b:Character) RETURN a.id",
              "MATCH (a:Character)-[:BETROTHED_TO]-(b:Character) RETURN a.id",
              "MATCH (a:Character)-[:IS_LOVER]-(b:Character) RETURN a.id"):
        try:
            bound |= {r[0] for r in rows(conn, q)}
        except Exception:
            pass
    try:
        bound |= {r[0] for r in rows(conn, "MATCH (a:Character)-[:CONCUBINE_OF]-"
                                           "(b:Character) RETURN a.id")}
    except Exception:
        pass
    pregnant = {r[0] for r in rows(
        conn, "MATCH (c:Character) WHERE c.pregnant_due IS NOT NULL RETURN c.id")}
    out = []
    for cid, name, g, noble, ph, roles in rows(
            conn, "MATCH (c:Character) WHERE coalesce(c.is_dead, false) = false "
                  "AND c.dob IS NOT NULL RETURN c.id, c.name, c.gender, "
                  "coalesce(c.is_noble, false), "
                  "coalesce(c.is_placeholder, false), c.roles ORDER BY c.id"):
        if cid == pid or "Player" in (roles or []) or cid in titled \
                or cid in bound or cid in pregnant:
            continue
        age = deeds.age_now(conn, cid)
        if age is None or not (22 <= age <= 38):
            continue
        out.append({"id": cid, "name": name, "g": g, "noble": bool(noble),
                    "ph": bool(ph), "roles": list(roles or [])})
    return out


def pick_pair(adults, used):
    men = [a for a in adults if a["g"] == "Male" and a["id"] not in used]
    women = [a for a in adults if a["g"] == "Female" and a["id"] not in used]
    if not men or not women:
        return None, None
    return men[0]["id"], women[0]["id"]


def best_fort(conn):
    """The fort with the biggest household and a room of its own."""
    from db.roster import fort_roster
    best, best_n = "", 0
    for (fid,) in rows(conn, "MATCH (f:LocationNode) WHERE f.type = "
                             "'Fortification' RETURN f.id ORDER BY f.id"):
        n = len(fort_roster(conn, fid, exclude_player=True, deep=True))
        if n > best_n:
            best, best_n = fid, n
    return best, best_n


def set_clock(conn, date, minute):
    conn.execute("MATCH (g:GameState) SET g.current_date = $d, "
                 "g.current_time = $t", {"d": date, "t": int(minute)})


# ---------------------------------------------------------------------------
# A. deaths
# ---------------------------------------------------------------------------

def section_deaths(conn, base, fort):
    print("\nA. deaths - death_engine.kill, post-commit")
    from db.roster import fort_roster
    pid = player_id(conn)
    titled = {r[0] for r in rows(conn, "MATCH (c:Character)-[:HOLDS_TITLE]->"
                                       "(:TitleNode) RETURN DISTINCT c.id")}
    crowd = [r for r in fort_roster(conn, fort, exclude_player=True, deep=True)
             if r["id"] not in titled and r["id"] != pid]
    check("a staffed fort with commoners to stage a death", len(crowd) >= 4,
          str(len(crowd)))
    if len(crowd) < 4:
        return
    victim = crowd[0]["id"]
    # ---- the mint moves no regard (a live soul: nothing is killed)
    live = crowd[1]["id"]
    before = regard_sum(conn)
    room = ld.location_of(conn, live)
    ld.on_death(conn, live, "old_age", base, place_id=room)
    after = regard_sum(conn)
    check("minting a natural death moves NO regard (learn feel=False)",
          before == after, f"{before} -> {after}")
    did_live = deeds.death_id(live)
    check("  (and it did mint, with household knowers)",
          bool(deeds.get(conn, did_live)) and len(deeds.knowers(conn, did_live)) > 1)
    # ---- a married survivor is widowed (a deed apiece, once)
    widow = crowd[2]["id"]
    wres = ld.on_death(conn, live, "old_age", base, place_id=room,
                       spouses=[widow])
    wid = (wres.get("widowed") or [None])[0]
    wd = deeds.get(conn, wid) if wid else None
    check("a living married spouse is WIDOWED: one widowed deed, the dead its "
          "'deceased', the widow knows it", bool(wd) and wd["kind"] == "widowed"
          and roles_of(conn, wid).get(live) == "deceased"
          and widow in {c for c, _v, _p in deeds.knowers(conn, wid)}, str(wd))
    nw = len(kind_ids(conn, "widowed"))
    ld.on_death(conn, live, "old_age", base, place_id=room, spouses=[widow])
    check("  a re-run duplicates nothing",
          len(kind_ids(conn, "widowed")) == nw, str(nw))
    # ---- the real kill
    check("old_age is no recorded death kind (DEATH_KINDS untouched)",
          deeds.DEATH_KINDS.get("old_age") is None
          and deeds.DEATH_KINDS.get("illness") is None)
    n0 = len(kind_ids(conn, "death_natural"))
    res = dth.kill(conn, victim, "old_age", at_minute=base + 5)
    check("kill(old_age) kills", bool(res) and res.get("dead") == victim, str(res))
    did = deeds.death_id(victim)
    d = deeds.get(conn, did)
    check("ONE death_natural deed minted by the kill",
          bool(d) and d["kind"] == "death_natural"
          and len(kind_ids(conn, "death_natural")) == n0 + 1, str(d and d["kind"]))
    check("  with a place (read BEFORE kill deleted LOCATED_IN)",
          bool(d) and bool(d["place_id"]), str(d and d["place_id"]))
    check("  the dead is its actor", roles_of(conn, did).get(victim) == "actor")
    known = {c for c, _v, _p in deeds.knowers(conn, did)}
    others = {r["id"] for r in crowd if r["id"] != victim}
    check("  household knowers learned it (told, in the fort)",
          len(known & others) >= 2, f"{len(known & others)} of {len(others)}")
    check("  the player was not added as a knower", pid not in known)
    check("  no crime, no victim: a death, not a killing",
          bool(d) and not d["crime_key"] and not d["victim_id"])
    dth.kill(conn, victim, "old_age", at_minute=base + 9)
    check("  a second kill adds nothing",
          len(kind_ids(conn, "death_natural")) == n0 + 1)
    # ---- a far soul's death is no news to this fort (no household at all)
    far = None
    for (cid, loc) in rows(conn, "MATCH (c:Character)-[:LOCATED_IN]->"
                                 "(l:LocationNode) WHERE l.type = 'Settlement' "
                                 "AND coalesce(c.is_dead, false) = false "
                                 "AND NOT 'Player' IN c.roles "
                                 "RETURN c.id, l.id ORDER BY c.id LIMIT 40"):
        if cid not in titled and not ld.home_fort(conn, loc):
            far = (cid, loc)
            break
    if far:
        dth.kill(conn, far[0], "illness", at_minute=base + 11)
        fk = {c for c, _v, _p in deeds.knowers(conn, deeds.death_id(far[0]))}
        check("a village death mints a deed but NO fort's household learns it",
              not (fk & others), str(len(fk & others)))
    # ---- a ruler's death: succession (+ investiture) after the COMMIT
    ruler = None
    for cid, in rows(conn, "MATCH (c:Character)-[:HOLDS_TITLE]->(t:TitleNode) "
                           "WHERE t.tier = 'Count' AND "
                           "coalesce(c.is_dead, false) = false "
                           "AND NOT 'Player' IN c.roles RETURN DISTINCT c.id "
                           "ORDER BY c.id"):
        ruler = cid
        break
    if not ruler:
        check("a Count to stage a succession (skipped: none)", True)
        return
    s0 = len(kind_ids(conn, "succession"))
    i0 = len(kind_ids(conn, "investiture"))
    res = dth.kill(conn, ruler, "illness", at_minute=base + 20)
    succs = (res or {}).get("successions") or []
    check("a Count's death passes his title", bool(succs), str(res and res.keys()))
    check("  a succession deed per title that changed hands",
          len(kind_ids(conn, "succession")) == s0 + len(succs),
          f"{len(kind_ids(conn, 'succession')) - s0} for {len(succs)}")
    heirs = {s["successor_id"] for s in succs}
    check("  ONE investiture per heir",
          len(kind_ids(conn, "investiture")) == i0 + len(heirs),
          f"{len(kind_ids(conn, 'investiture')) - i0} for {len(heirs)}")
    if succs:
        sd = [x for x in kind_ids(conn, "succession")
              if one(conn, "MATCH (c:Character {id: $c})-[:INVOLVED_IN]->"
                           "(d:Deed {id: $d}) WHERE d.kind = 'succession' "
                           "RETURN d.id", {"c": succs[0]["successor_id"], "d": x})]
        check("  the heir is the succession's actor, the dead its 'deceased'",
              bool(sd) and roles_of(conn, sd[-1]).get(ruler) == "deceased")


# ---------------------------------------------------------------------------
# B. births
# ---------------------------------------------------------------------------

def mother_row(conn, cid, due, by):
    r = one(conn, "MATCH (c:Character {id: $c}) RETURN c.name, c.dob, c.gender, "
                  "coalesce(c.is_noble, false), "
                  "coalesce(c.is_placeholder, false), c.roles", {"c": cid})
    return {"cid": cid, "name": r[0], "dob": r[1], "gender": r[2],
            "noble": bool(r[3]), "placeholder": bool(r[4]),
            "roles": list(r[5] or []), "due": due, "by": by}


def make_pregnant(conn, cid, by, due, since):
    conn.execute("MATCH (c:Character {id: $c}) SET c.pregnant_due = $d, "
                 "c.pregnant_by = $b, c.pregnant_since = $s",
                 {"c": cid, "d": due, "b": by or "", "s": since})


def section_births(conn, d0, adults, used):
    print("\nB. births - stillbirth, bastard and married births, miscarriage")
    day_ord = d0.toordinal()
    saved = (lc.STILLBIRTH_P, lc.TWINS_P, lc.MATERNAL_DEATH_P,
             lc.MISCARRIAGE_P_DAY)
    lc.TWINS_P = 0.0
    lc.MATERNAL_DEATH_P = 0.0
    try:
        man, woman = pick_pair(adults, used)
        used.update({man, woman})
        if not man:
            check("free adults for the births (skipped: none)", True)
            return
        # ---- forced stillbirth
        lc.STILLBIRTH_P = 1.0
        make_pregnant(conn, woman, man, d0, d0 - datetime.timedelta(days=280))
        chars0 = n_of(conn, "MATCH (c:Character) RETURN count(c)")
        s0 = len(kind_ids(conn, "stillbirth"))
        b0 = len(kind_ids(conn, "birth"))
        stress0 = one(conn, "MATCH (c:Character {id: $c}) RETURN c.stress",
                      {"c": woman})[0] or 0
        lc._give_birth(conn, mother_row(conn, woman, d0, man), day_ord, [], {})
        check("a forced stillbirth mints NO Character node",
              n_of(conn, "MATCH (c:Character) RETURN count(c)") == chars0)
        pr = one(conn, "MATCH (c:Character {id: $c}) RETURN c.pregnant_due, "
                       "c.pregnant_by, c.pregnant_since", {"c": woman})
        check("  the pregnancy columns are cleared as a delivery clears them",
              pr[0] is None and not pr[1] and pr[2] is None, str(pr))
        sids = kind_ids(conn, "stillbirth")
        check("  ONE stillbirth deed, and no birth deed",
              len(sids) == s0 + 1 and len(kind_ids(conn, "birth")) == b0)
        sd = deeds.get(conn, sids[-1]) if sids else None
        check("  private to the mother (actor), the unbound father no party",
              bool(sd) and roles_of(conn, sids[-1]).get(woman) == "actor"
              and man not in roles_of(conn, sids[-1]), str(roles_of(conn, sids[-1])))
        check("  the father is not even a knower of the loss",
              bool(sd) and not knows(conn, man, sids[-1]))
        stress1 = one(conn, "MATCH (c:Character {id: $c}) RETURN c.stress",
                      {"c": woman})[0] or 0
        check("  the mother's stress rose (grief)", stress1 > stress0,
              f"{stress0} -> {stress1}")
        # a replay of the same labour converges on one deed
        make_pregnant(conn, woman, man, d0, d0 - datetime.timedelta(days=280))
        lc._give_birth(conn, mother_row(conn, woman, d0, man), day_ord, [], {})
        check("  the same labour replayed adds no second deed",
              len(kind_ids(conn, "stillbirth")) == s0 + 1)

        # ---- a bastard's birth: the father is no party on the public deed
        lc.STILLBIRTH_P = 0.0
        man2, woman2 = pick_pair(adults, used)
        used.update({man2, woman2})
        d1 = d0 + datetime.timedelta(days=1)
        make_pregnant(conn, woman2, man2, d1, d1 - datetime.timedelta(days=280))
        ids0 = {r[0] for r in rows(conn, "MATCH (c:Character) RETURN c.id")}
        lc._give_birth(conn, mother_row(conn, woman2, d1, man2),
                       d1.toordinal(), [], {})
        new = sorted({r[0] for r in rows(conn, "MATCH (c:Character) RETURN c.id")}
                     - ids0)
        check("a normal labour mints the child node", len(new) == 1, str(new))
        bid = f"deed_birth_{new[0]}" if new else ""
        bd = deeds.get(conn, bid) if bid else None
        check("  ONE birth deed for it", bool(bd) and bd["kind"] == "birth")
        rl = roles_of(conn, bid) if bd else {}
        check("  the bastard's father is NEVER a party on the public deed",
              man2 not in rl and rl.get(woman2) == "actor"
              and rl.get(new[0]) == "child", str(rl))
        check("  nor does he learn it as news", not knows(conn, man2, bid))
        check("  the mother's kin / household learned it",
              len(deeds.knowers(conn, bid)) >= 1)

        # ---- a mother who dies in childbed: death_childbirth names the child
        man4, woman4 = pick_pair(adults, used)
        if man4:
            used.update({man4, woman4})
            lc.MATERNAL_DEATH_P = 1.0
            d4 = d0 + datetime.timedelta(days=4)
            make_pregnant(conn, woman4, man4, d4,
                          d4 - datetime.timedelta(days=280))
            ids0 = {r[0] for r in rows(conn, "MATCH (c:Character) RETURN c.id")}
            lc._give_birth(conn, mother_row(conn, woman4, d4, man4),
                           d4.toordinal(), [], {})
            lc.MATERNAL_DEATH_P = 0.0
            kid = sorted({r[0] for r in rows(conn, "MATCH (c:Character) "
                                                   "RETURN c.id")} - ids0)
            dd = deeds.get(conn, deeds.death_id(woman4))
            check("a mother dead in childbed: death_childbirth, child named",
                  bool(dd) and dd["kind"] == "death_childbirth" and bool(kid)
                  and roles_of(conn, dd["id"]).get(kid[0]) == "child",
                  str(dd and dd["kind"]))

        # ---- a married couple's birth names the father
        couple = one(conn, "MATCH (h:Character)-[:MARRIED_TO]->(w:Character) "
                           "WHERE h.gender = 'Male' AND w.gender = 'Female' "
                           "AND coalesce(h.is_dead, false) = false "
                           "AND coalesce(w.is_dead, false) = false "
                           "AND w.pregnant_due IS NULL "
                           "AND NOT 'Player' IN h.roles "
                           "AND NOT 'Player' IN w.roles "
                           "RETURN h.id, w.id ORDER BY h.id, w.id")
        if couple:
            h, w = couple
            d2 = d0 + datetime.timedelta(days=2)
            make_pregnant(conn, w, h, d2, d2 - datetime.timedelta(days=280))
            ids0 = {r[0] for r in rows(conn, "MATCH (c:Character) RETURN c.id")}
            lc._give_birth(conn, mother_row(conn, w, d2, h), d2.toordinal(),
                           [], {})
            new2 = sorted({r[0] for r in rows(conn, "MATCH (c:Character) "
                                                    "RETURN c.id")} - ids0)
            rl2 = roles_of(conn, f"deed_birth_{new2[0]}") if new2 else {}
            check("a MARRIED couple's birth deed names the father",
                  rl2.get(h) == "father", str(rl2))
        else:
            check("a married couple to stage a legitimate birth "
                  "(skipped: none free)", True)

        # ---- a forced miscarriage in the early months
        man3, woman3 = pick_pair(adults, used)
        used.update({man3, woman3})
        lc.MISCARRIAGE_P_DAY = 1.0
        d3 = d0 + datetime.timedelta(days=3)
        make_pregnant(conn, woman3, man3,
                      d3 + datetime.timedelta(days=200),
                      d3 - datetime.timedelta(days=80))
        row3 = mother_row(conn, woman3, d3 + datetime.timedelta(days=200), man3)
        m0 = len(kind_ids(conn, "miscarriage"))
        chars1 = n_of(conn, "MATCH (c:Character) RETURN count(c)")
        st_a = one(conn, "MATCH (c:Character {id: $c}) RETURN c.stress",
                   {"c": woman3})[0] or 0
        got = lc._maybe_miscarry(conn, row3, d3.toordinal(), [], {})
        check("a forced miscarriage fires in the early months", got is True)
        pr = one(conn, "MATCH (c:Character {id: $c}) RETURN c.pregnant_due, "
                       "c.pregnant_by, c.pregnant_since", {"c": woman3})
        check("  the pregnancy is cleared", pr[0] is None and not pr[1]
              and pr[2] is None, str(pr))
        st_b = one(conn, "MATCH (c:Character {id: $c}) RETURN c.stress",
                   {"c": woman3})[0] or 0
        check("  a loss before she KNOWS (80 days) is SILENT: no deed, no "
              "stress, no Character",
              len(kind_ids(conn, "miscarriage")) == m0 and st_a == st_b
              and n_of(conn, "MATCH (c:Character) RETURN count(c)") == chars1,
              f"{len(kind_ids(conn, 'miscarriage')) - m0} deeds, "
              f"stress {st_a}->{st_b}")
        # once she knows (110 days = 3 months) it is a private deed
        make_pregnant(conn, woman3, man3,
                      d3 + datetime.timedelta(days=170),
                      d3 - datetime.timedelta(days=110))
        row3 = mother_row(conn, woman3, d3 + datetime.timedelta(days=170), man3)
        got = lc._maybe_miscarry(conn, row3, d3.toordinal(), [], {})
        mids = kind_ids(conn, "miscarriage")
        check("  a loss she KNEW of (110 days) mints ONE miscarriage, no "
              "Character", got is True and len(mids) == m0 + 1
              and n_of(conn, "MATCH (c:Character) RETURN count(c)") == chars1)
        mk = {c for c, _v, _p in deeds.knowers(conn, mids[-1])} if mids else set()
        check("  private: the mother knows, the unbound lover does not",
              woman3 in mk and man3 not in mk, str(mk))
        # not once her belly shows
        make_pregnant(conn, woman3, man3,
                      d3 + datetime.timedelta(days=60),
                      d3 - datetime.timedelta(days=220))
        row3 = mother_row(conn, woman3, d3 + datetime.timedelta(days=60), man3)
        check("  no miscarriage after the belly shows (5 months)",
              lc._maybe_miscarry(conn, row3, d3.toordinal(), [], {}) is False)
        conn.execute("MATCH (c:Character {id: $c}) SET c.pregnant_due = NULL, "
                     "c.pregnant_by = '', c.pregnant_since = NULL",
                     {"c": woman3})

        # ---- the player's own child: he keeps his 'father' role when the
        # parents are bound; word of the birth carries the deed
        pid = player_id(conn)
        wife = next((a for a in adults if a["g"] == "Female"
                     and a["id"] not in used), None) if pid else None
        if pid and wife:
            used.add(wife["id"])
            conn.execute("MATCH (a:Character {id: $a}), (b:Character {id: $b}) "
                         "CREATE (a)-[:MARRIED_TO]->(b)",
                         {"a": pid, "b": wife["id"]})
            d6 = d0 + datetime.timedelta(days=6)
            make_pregnant(conn, wife["id"], pid, d6,
                          d6 - datetime.timedelta(days=280))
            ids0 = {r[0] for r in rows(conn, "MATCH (c:Character) RETURN c.id")}
            lc._give_birth(conn, mother_row(conn, wife["id"], d6, pid),
                           d6.toordinal(), [], {})
            new6 = sorted({r[0] for r in rows(conn, "MATCH (c:Character) "
                                                    "RETURN c.id")} - ids0)
            r6 = roles_of(conn, f"deed_birth_{new6[0]}") if new6 else {}
            check("the player keeps 'father' on his own wife's child's birth",
                  r6.get(pid) == "father" and knows_or_told(
                      conn, pid, f"deed_birth_{new6[0]}"),
                  str(r6))
            # the servant's/stranger's loss sends the lord no word; his wife's does
            from db import word as _word
            sent = []
            orig = _word.send_word
            _word.send_word = lambda *a, **k: sent.append(k.get("kind")) or 1
            try:
                stranger = mother_row(conn, woman3, d3, man3)
                stranger["noble"] = True
                lc._lose_child(conn, stranger, None, d3.toordinal(), [],
                               "{m} was delivered of a child born still.")
                n_stranger = len(sent)
                spouse = mother_row(conn, wife["id"], d3, pid)
                spouse["noble"] = True
                lc._lose_child(conn, spouse, None, d3.toordinal(), [],
                               "{m} was delivered of a child born still.")
            finally:
                _word.send_word = orig
            check("a stranger's loss sends the lord NO word",
                  n_stranger == 0, str(n_stranger))
            check("  but the loss of his own wife's child does",
                  len(sent) == 1, str(sent))
            conn.execute("MATCH (a:Character {id: $a})-[r:MARRIED_TO]->"
                         "(b:Character {id: $b}) DELETE r",
                         {"a": pid, "b": wife["id"]})
        else:
            check("a player and a free wife (skipped)", True)
    finally:
        (lc.STILLBIRTH_P, lc.TWINS_P, lc.MATERNAL_DEATH_P,
         lc.MISCARRIAGE_P_DAY) = saved


# ---------------------------------------------------------------------------
# C. weddings (and G's open-parent fixture)
# ---------------------------------------------------------------------------

def open_affair(conn, a, b, minute):
    return deeds.record(
        conn, "intimacy", a, partner_ids=[b], minute=minute, origin="worldgen",
        ongoing=True, crime_key="", ref_id="Adulterer", facts=["unwed"],
        deed_id=f"deed_probe_affair_{a[:8]}_{b[:8]}")


def section_weddings(conn, d0, adults, used, fort):
    print("\nC. weddings - betrothal, wedding, the rite")
    from db.roster import fort_roster
    man, woman = pick_pair(adults, used)
    used.update({man, woman})
    if not man:
        check("free adults for a wedding (skipped: none)", True)
        return
    today = d0
    base = today.toordinal() * 1440
    aff = open_affair(conn, man, woman, base - 40 * 1440)
    check("fixture: an open parent affair between them",
          bool(aff) and bool(one(conn, "MATCH (d:Deed {id: $d}) WHERE "
                                       "d.ongoing = true RETURN d.id", {"d": aff})))
    wed_day = today + datetime.timedelta(days=20)
    # world-gen default: mints nothing
    ok = rm.betroth(conn, man, woman, wed_day)
    check("betroth (default, world-gen) writes the promise", ok is True)
    check("  and mints NO deed (the Annals' job)",
          not deeds_of_pair(conn, "betrothal", man, woman))
    for x, y in ((man, woman), (woman, man)):
        conn.execute("MATCH (a:Character {id: $a})-[r:BETROTHED_TO]->"
                     "(b:Character {id: $b}) DELETE r", {"a": x, "b": y})
    ok = rm.betroth(conn, man, woman, wed_day, deed=True)
    check("betroth(deed=True) mints ONE betrothal",
          ok is True and len(deeds_of_pair(conn, "betrothal", man, woman)) == 1,
          str(deeds_of_pair(conn, "betrothal", man, woman)))
    ok = rm.wed(conn, man, woman, today, deed=True)
    check("wed(deed=True) weds them", ok is True)
    w_ids = deeds_of_pair(conn, "wedding", man, woman)
    check("  ONE wedding deed (groom actor, bride 'bride')", len(w_ids) == 1
          and roles_of(conn, w_ids[0]).get(man) == "actor"
          and roles_of(conn, w_ids[0]).get(woman) == "bride", str(w_ids))
    pd = deeds.get(conn, aff)
    check("  their open affair closed: ongoing false, end_minute set",
          bool(pd) and not pd["ongoing"] and end_of(conn, aff) > 0,
          str(pd and (pd["ongoing"], end_of(conn, aff))))
    check("  and the marriage minted NO affair_ended",
          not deeds_of_pair(conn, "affair_ended", man, woman))
    kin_before = {c for c, _v, _p in deeds.knowers(conn, w_ids[0])} if w_ids else set()
    # ---- the rite resolves: congregation added, NO second wedding
    crowd = [r["id"] for r in fort_roster(conn, fort, exclude_player=True, deep=True)
             if r["id"] not in (man, woman)][:6]
    ev = {"id": "evw_probe_d3", "template_key": "wedding_rite",
          "subject_id": man, "target_id": woman, "state": "scheduled",
          "abs_minute": base + 11 * 60, "duration_min": 120, "room_id": "",
          "detail_obj": {"congregation": crowd + [man, woman], "flags": {}}}
    de._resolve_ceremony(conn, ev)
    check("the wedding_rite resolve mints NO second wedding",
          len(deeds_of_pair(conn, "wedding", man, woman)) == 1)
    wd = deeds.get(conn, w_ids[0]) if w_ids else None
    check("  it set end_minute on that marriage's deed",
          bool(wd) and end_of(conn, w_ids[0]) == base + 11 * 60 + 120,
          str(end_of(conn, w_ids[0])))
    kin_after = {c for c, _v, _p in deeds.knowers(conn, w_ids[0])} if w_ids else set()
    check("  and added the congregation as knowers",
          bool(crowd) and set(crowd) <= kin_after, f"{len(crowd)} of "
          f"{len(set(crowd) & kin_after)}")
    check("  who are guests on the deed", bool(crowd) and
          roles_of(conn, w_ids[0]).get(crowd[0]) == "guest")
    wr = roles_of(conn, w_ids[0]) if w_ids else {}
    check("  the groom and bride are no guests at their own wedding",
          wr.get(man) == "actor" and wr.get(woman) == "bride"
          and "guest" not in {r for c, r in deeds.involved(conn, w_ids[0])
                              if c in (man, woman)},
          str(wr.get(man)) + "/" + str(wr.get(woman)))
    de._resolve_ceremony(conn, ev)
    check("  resolving again (flag-guarded) changes nothing",
          len(deeds_of_pair(conn, "wedding", man, woman)) == 1)
    # ---- a wed() without the flag mints nothing
    man2, woman2 = pick_pair(adults, used)
    if man2:
        used.update({man2, woman2})
        rm.wed(conn, man2, woman2, today)
        check("wed() default (world-gen) mints no wedding",
              not deeds_of_pair(conn, "wedding", man2, woman2))


# ---------------------------------------------------------------------------
# D. rites
# ---------------------------------------------------------------------------

def section_rites(conn, d0, fort):
    print("\nD. rites - feasts, naming, funeral")
    from db.roster import fort_roster
    base = d0.toordinal() * 1440
    roster = [r["id"] for r in fort_roster(conn, fort, exclude_player=True, deep=True)]
    if len(roster) < 5:
        check("a fort to hold the rites (skipped)", True)
        return
    officiant, cong = roster[0], roster[1:7]

    def ev_of(key, eid, **kw):
        det = {"congregation": cong, "flags": {}, "feast_name": "Midsummer",
               "rite_style": "catholic"}
        det.update(kw.pop("detail", {}))
        return {"id": eid, "template_key": key, "subject_id": officiant,
                "target_id": kw.pop("target", ""), "state": "scheduled",
                "abs_minute": base + 16 * 60, "duration_min": 180,
                "room_id": "", "detail_obj": det}

    f0 = len(kind_ids(conn, "feast"))
    for key in ("feast_rite", "holy_service"):
        de._resolve_ceremony(conn, ev_of(key, f"evh_probe_d3_{key}"))
    check("feast_rite and holy_service mint NOTHING",
          len(kind_ids(conn, "feast")) == f0)
    rev = ev_of("feast_revel", "evh_probe_d3_revel")
    de._resolve_ceremony(conn, rev)
    check("feast_revel mints ONE feast", len(kind_ids(conn, "feast")) == f0 + 1)
    fid = f"deed_feast_{deeds.h('evh_probe_d3_revel')}"
    fd = deeds.get(conn, fid)
    check("  guests and an end minute on it",
          bool(fd) and end_of(conn, fid) == base + 16 * 60 + 180
          and knows(conn, cong[0], fid), str(end_of(conn, fid)))
    de._resolve_ceremony(conn, rev)
    ld.on_ceremony(conn, rev)
    check("  a replay (flag, and the deed id) adds none",
          len(kind_ids(conn, "feast")) == f0 + 1)
    de._resolve_ceremony(conn, ev_of("blot_ceremony", "evh_probe_d3_blot"))
    check("blot_ceremony mints one feast too",
          len(kind_ids(conn, "feast")) == f0 + 2)
    # ---- baptism -> naming
    n0 = len(kind_ids(conn, "naming"))
    kid = next((c for c in roster if c not in (officiant,)), None)
    bev = ev_of("baptism_rite", "evb_probe_d3", target=cong[0],
                detail={"child": kid})
    de._resolve_ceremony(conn, bev)
    check("baptism_rite mints ONE naming",
          len(kind_ids(conn, "naming")) == n0 + 1)
    # ---- a bastard's naming: the unwed father is no 'parent' on the deed
    gmap = {r[0]: r[1] for r in rows(
        conn, "MATCH (c:Character) WHERE c.id IN $ids RETURN c.id, c.gender",
        {"ids": roster})}
    fa = next((c for c in roster if gmap.get(c) == "Male"), None)
    mo = next((c for c in roster if gmap.get(c) == "Female"
               and not ld.parents_bound(conn, c, fa)), None)
    kid2 = next((c for c in reversed(roster) if c not in (fa, mo, kid)), None)
    if fa and mo and kid2:
        nev = ev_of("baptism_rite", "evb_probe_d3_bastard", target=mo,
                    detail={"child": kid2})
        nev["subject_id"] = fa
        de._resolve_ceremony(conn, nev)
        nr = roles_of(conn, f"deed_naming_{kid2}")
        check("a bastard's naming names the mother and OMITS the father",
              nr.get(mo) == "parent" and fa not in nr, str(nr))
    else:
        check("a pair to stage a bastard's naming (skipped)", True)
    # ---- funeral_beat
    dead = cong[2]
    fu0 = len(kind_ids(conn, "funeral"))
    fev = {"id": "evf_probe_d3", "template_key": "funeral_beat",
           "subject_id": dead, "target_id": cong[0], "state": "scheduled",
           "abs_minute": base + 9 * 60, "duration_min": 90, "room_id": "",
           "detail_obj": {"mourners": [cong[0], cong[1], cong[3]], "flags": {},
                          "rite": "pyre"}}
    de._resolve_funeral(conn, fev)
    check("funeral_beat mints ONE funeral", len(kind_ids(conn, "funeral"))
          == fu0 + 1)
    fdid = f"deed_funeral_{dead}"
    fdd = deeds.get(conn, fdid)
    check("  rite from the detail, mourners know it, chief mourner role",
          bool(fdd) and "what:pyre" in fdd["facts"] and knows(conn, cong[1], fdid)
          and roles_of(conn, fdid).get(cong[0]) == "chief_mourner")
    de._resolve_funeral(conn, fev)
    check("  resolving again adds none", len(kind_ids(conn, "funeral")) == fu0 + 1)


# ---------------------------------------------------------------------------
# E. titles (a peace moves a title)
# ---------------------------------------------------------------------------

def section_titles(conn, d0):
    print("\nE. titles - a peace that moves a title")
    from db import war_engine as we
    ctx = we.WarContext(conn, d0.toordinal())
    evs = [e for e in we._evaluators(conn)
           if not e.startswith("probe_") and ctx.strength(e) > 0
           and ctx.ruler_of(e)]
    tops = sorted({ctx.realm_top(e) for e in evs})
    if len(tops) < 2:
        check("two ruled realms for a peace (skipped)", True)
        return
    a_top, b_top = tops[0], tops[1]
    goal = next((t for t in sorted(ctx.members(b_top))
                 if ctx._title.get(t, ("",))[0] == "Count"), b_top)
    claimant = ctx.ruler_of(a_top)
    holder = one(conn, "MATCH (c:Character)-[:HOLDS_TITLE]->(t:TitleNode "
                       "{id: $t}) RETURN c.id", {"t": goal})
    day = d0.toordinal() - 300
    c = we.WarContext(conn, day)
    wid = we._declare_war(conn, c, "cb_claim", a_top, b_top,
                          {"goal_title": goal, "claimant_cid": claimant}, day, [])
    conn.execute("MATCH (w:WarNode {id: $id}) SET w.status = 'raging', "
                 "w.score = 60", {"id": wid})
    war = next((x for x in we.active_wars(conn) if x["id"] == wid), None)
    check("fixture: a raging cb_claim war with a claimant", bool(war) and bool(claimant))
    if not war:
        return
    t0 = len(kind_ids(conn, "title_transfer"))
    we._make_peace(conn, war, "attacker", d0.toordinal(), [])
    now_holder = one(conn, "MATCH (c:Character)-[:HOLDS_TITLE]->(t:TitleNode "
                           "{id: $t}) RETURN c.id", {"t": goal})
    moved = bool(now_holder) and now_holder[0] == claimant and (
        not holder or holder[0] != claimant)
    check("the peace moved the title to the claimant", moved,
          f"{holder} -> {now_holder}")
    tids = kind_ids(conn, "title_transfer")
    check("ONE title_transfer minted after the commit", len(tids) == t0 + 1,
          f"{len(tids) - t0}")
    if len(tids) == t0 + 1:
        new = tids[-1] if tids[-1] not in tids[:t0] else tids[0]
        rl = roles_of(conn, new)
        check("  receiver is the actor; the old holder rides as 'loser'",
              rl.get(claimant) == "actor" and (not holder
                                               or rl.get(holder[0]) == "loser"),
              str(rl))
    stored = one(conn, "MATCH (w:WarNode {id: $id}) RETURN w.detail", {"id": wid})
    check("  the stored war detail carries no descriptor",
          bool(stored) and "_deed" not in (stored[0] or ""))
    # a peace replayed does not mint again
    we._make_peace(conn, war, "attacker", d0.toordinal(), [])
    check("  a second _make_peace (war ended) mints none",
          len(kind_ids(conn, "title_transfer")) == t0 + 1)


# ---------------------------------------------------------------------------
# F. alliances
# ---------------------------------------------------------------------------

def section_alliances(conn, d0):
    print("\nF. alliances - formed and broken")
    from db import alliances as al
    from db import war_engine as we
    ctx = we.WarContext(conn, d0.toordinal())
    evs = [e for e in we._evaluators(conn)
           if not e.startswith("probe_") and ctx.strength(e) > 0
           and ctx.ruler_of(e)]
    tops = sorted({al.realm_key(conn, ctx.realm_top(e)) for e in evs})
    pair = None
    for i, ta in enumerate(tops):
        for tb in tops[i + 1:]:
            if not al.consent_why(conn, ta, tb):
                pair = (ta, tb)
                break
        if pair:
            break
    if not pair:
        check("two realms that may ally (skipped: none)", True)
        return
    ta, tb = pair
    day = d0.toordinal()
    f0 = len(kind_ids(conn, "alliance_formed"))
    al.consent(conn, ta, tb, day)
    check("consent() with no flag (world-gen) mints NO deed",
          len(kind_ids(conn, "alliance_formed")) == f0)
    st = al.load_state(conn)
    st["consents"].pop(al.pair_key(ta, tb), None)
    al.save_state(conn, st)
    al.invalidate()
    al.consent(conn, ta, tb, day, [], deed=True)
    check("consent(deed=True) mints ONE alliance_formed (ongoing)",
          len(kind_ids(conn, "alliance_formed")) == f0 + 1)
    fid = kind_ids(conn, "alliance_formed")[-1]
    fd = deeds.get(conn, fid)
    check("  the two rulers are in it", bool(fd) and len(roles_of(conn, fid)) >= 2
          and bool(fd["ongoing"]))
    b0 = len(kind_ids(conn, "alliance_broken"))
    st = al.load_state(conn)
    # The deed-reactions epic (merged 10-21, gate 74e16c76) lets the KIN who
    # know a deed think the worse of its doer, so a world whose rulers have
    # kin (northwatchmoor) moves THEIR regard of the breaker. What this check
    # pins is that the deed never touches the regard BETWEEN THE TWO RULERS:
    # that is the alliance's BREAK_OPINION, bumped once by break_alliance.
    _ra, _rb = al.ruler_of(conn, ta), al.ruler_of(conn, tb)

    def _pair_regard():
        tot = 0
        for t in ("OPINION_OF", "TRUST_OF", "FEAR_OF"):
            tot += n_of(conn, f"MATCH (a:Character)-[r:{t}]->(b:Character) "
                              f"WHERE (a.id = '{_ra}' AND b.id = '{_rb}') "
                              f"OR (a.id = '{_rb}' AND b.id = '{_ra}') "
                              f"RETURN coalesce(sum(r.score), 0)")
        return tot
    reg0 = _pair_regard()
    al._record_broken(st, al.pair_key(ta, tb), day + 5,
                      "refused the call to arms", conn=conn, breaker=ta)
    check("  the broken-pact deed moves NO regard between the two rulers "
          "(BREAK_OPINION is the alliance's, once)", _pair_regard() == reg0,
          f"{reg0} -> {_pair_regard()}")
    check("_record_broken (conn passed) mints ONE alliance_broken",
          len(kind_ids(conn, "alliance_broken")) == b0 + 1)
    bd = deeds.get(conn, kind_ids(conn, "alliance_broken")[-1])
    ra = al.ruler_of(conn, ta)
    check("  the breaker is its actor", bool(bd) and roles_of(
        conn, bd["id"]).get(ra) == "actor", str(roles_of(conn, bd["id"]) if bd else ""))
    fd2 = deeds.get(conn, fid)
    check("  and the formed alliance deed is closed",
          bool(fd2) and not fd2["ongoing"] and end_of(conn, fid) > 0)
    st2 = al.load_state(conn)
    al._record_broken(st2, al.pair_key(ta, tb), day + 6, "x")
    check("_record_broken without a conn mints nothing (old signature safe)",
          len(kind_ids(conn, "alliance_broken")) == b0 + 1)


# ---------------------------------------------------------------------------
# G. affairs
# ---------------------------------------------------------------------------

def section_affairs(conn, d0, adults, used):
    print("\nG. affairs - the one closer")
    from db import lovers
    man, woman = pick_pair(adults, used)
    used.update({man, woman})
    if not man:
        check("free adults for an affair (skipped)", True)
        return
    base = d0.toordinal() * 1440
    parent = open_affair(conn, man, woman, base - 100 * 1440)
    occ = deeds.record(conn, "intimacy", man, partner_ids=[woman],
                       minute=base - 3 * 1440, origin="play", ongoing=True,
                       crime_key="", deed_id="deed_probe_occurrence_d3")
    conn.execute("MATCH (d:Deed {id: $d}) SET d.part_of = $p",
                 {"d": occ, "p": parent})
    de._ensure_flag_edge(conn, man, woman, "IS_LOVER")
    t = base + 600
    a0 = len(kind_ids(conn, "affair_ended"))
    ok = lovers.break_up(conn, man, woman, t)
    check("lovers.break_up ends the bond", ok is True)
    pd = deeds.get(conn, parent)
    check("  the parent affair is closed: ongoing false, end_minute = the day",
          bool(pd) and not pd["ongoing"] and end_of(conn, parent) == t,
          str(pd and (pd["ongoing"], end_of(conn, parent))))
    od = deeds.get(conn, occ)
    check("  an occurrence (part_of set) is no parent: left alone",
          bool(od) and bool(od["ongoing"]) and end_of(conn, occ) == 0)
    ids = kind_ids(conn, "affair_ended")
    check("  ONE affair_ended minted", len(ids) == a0 + 1, f"{len(ids) - a0}")
    ae = ids[-1] if ids else ""
    ks = {c for c, _v, _p in deeds.knowers(conn, ae)} if ae else set()
    check("  secret: the pair alone know it", ks == {man, woman}, str(ks))
    check("  a second break_up (no IS_LOVER) mints nothing more",
          lovers.break_up(conn, man, woman, t + 10) is False
          and len(kind_ids(conn, "affair_ended")) == a0 + 1)
    # the closer called straight: nothing open, nothing minted
    r = ld.close_affair(conn, man, woman, t + 20, mint=True)
    check("close_affair with nothing open closes and mints nothing",
          r == [] and len(kind_ids(conn, "affair_ended")) == a0 + 1)
    # death closes silently
    m2, w2 = pick_pair(adults, used)
    if m2:
        used.update({m2, w2})
        p2 = open_affair(conn, m2, w2, base - 90 * 1440)
        ld.close_affairs_of(conn, m2, t + 30, mint=False)
        p2d = deeds.get(conn, p2)
        check("close_affairs_of (death) closes the affair and mints no deed",
              bool(p2d) and not p2d["ongoing"]
              and len(kind_ids(conn, "affair_ended")) == a0 + 1)


# ---------------------------------------------------------------------------
# H. the Span
# ---------------------------------------------------------------------------

def section_span(conn, d0, fort):
    print("\nH. span - one hunt deed for four beats")
    from db import span_pursuits as sp
    pid = player_id(conn)
    if not pid:
        check("a player lord for the span (skipped)", True)
        return
    span = {"id": "sp_probe_d3", "days": 7, "start_day": d0.toordinal(),
            "lord_id": pid, "fort_id": fort}
    h0 = len(kind_ids(conn, "hunt"))
    recs = []
    for beat in range(4):
        recs.append(sp.resolve_beat(conn, span, pid, 0, beat, pursuit="hunt"))
    ran = [r for r in recs if not r.get("skipped")]
    check("four hunt beats resolved", len(ran) == 4,
          str([r.get("reason") for r in recs]))
    check("FOUR beats mint ONE hunt deed", len(kind_ids(conn, "hunt")) == h0 + 1,
          f"{len(kind_ids(conn, 'hunt')) - h0}")
    check("  the flag lives in the span state", bool(span.get("life_deeds")))
    hd = deeds.get(conn, kind_ids(conn, "hunt")[-1])
    check("  the lord is its actor", bool(hd) and roles_of(
        conn, hd["id"]).get(pid) == "actor")
    sp.resolve_beat(conn, span, pid, 0, 4, pursuit="hunt")
    check("  a fifth beat mints none", len(kind_ids(conn, "hunt")) == h0 + 1)
    sp2 = dict(span)
    sp2["id"] = "sp_probe_d3_b"
    sp2.pop("life_deeds", None)
    sp.resolve_beat(conn, sp2, pid, 0, 0, pursuit="hunt")
    check("  another Span's hunt is its own deed",
          len(kind_ids(conn, "hunt")) == h0 + 2)


# ---------------------------------------------------------------------------
# I. Kuzu 10
# ---------------------------------------------------------------------------

def section_batch(conn, d0, adults, used):
    print("\nJ. deed-reactions batch - naming for all, office, fealty, illness")
    from db import religion_engine as relg
    from db import physician_engine as pe
    import random
    base = d0.toordinal() * 1440
    men = [a for a in adults if a["g"] == "Male" and a["id"] not in used]
    women = [a for a in adults if a["g"] == "Female" and a["id"] not in used]
    if len(men) < 3 or len(women) < 2:
        check("J: a cast (skipped)", True)
        return
    m1, m2, m3 = men[0]["id"], men[1]["id"], men[2]["id"]
    w1 = women[0]["id"]
    used.update({m1, m2, m3, w1})
    # NAMING: a week-old non-noble babe (an adult stands in) gets a naming
    # from the daily pass; a replay adds none.
    conn.execute("MATCH (c:Character {id: $c}) SET c.dob = $d, c.is_noble = false",
                 {"c": m3, "d": d0 - datetime.timedelta(days=7)})
    n0 = len(kind_ids(conn, "naming"))
    relg._name_the_rest(conn, d0, set())
    nid = f"deed_naming_{m3}"
    n_after = len(kind_ids(conn, "naming"))
    # (the sweep may also name other fresh babes the earlier sections made)
    check("J.1 a commoner's babe is named a week on", bool(deeds.get(conn, nid))
          and n_after >= n0 + 1, f"{n0} {n_after} {deeds.get(conn, nid)}")
    relg._name_the_rest(conn, d0, set())
    check("J.1b a replay adds none", len(kind_ids(conn, "naming")) == n_after)
    relg._name_the_rest(conn, d0, {m3})
    # a babe the baptism took is skipped (id differs only if not minted)
    # OFFICE
    o_before = set(kind_ids(conn, "office_granted"))
    o0 = len(o_before)
    ld.office_granted(conn, m1, m2, "steward", d0.toordinal())
    ld.office_granted(conn, m1, m2, "steward", d0.toordinal())
    # the deed THIS call minted (a world may already hold office deeds that
    # sort after it)
    od = sorted(set(kind_ids(conn, "office_granted")) - o_before)[-1]
    orl = roles_of(conn, od)
    from db import deed_record as _dr
    oline = _dr.lines(conn, None, [od])
    check("J.2 office_granted mints ONE (idempotent): the OFFICER is the actor, "
          "the lord rides as 'lord', and it renders",
          len(kind_ids(conn, "office_granted")) == o0 + 1
          and orl.get(m2) == "actor" and orl.get(m1) == "lord"
          and len(oline) == 1 and "steward" in oline[0]
          and "'s seat" not in oline[0], str(oline))

    def _opn(a, b):
        r = one(conn, "MATCH (x:Character {id: $a})-[r:OPINION_OF]->"
                      "(y:Character {id: $b}) RETURN r.score", {"a": a, "b": b})
        return int(r[0]) if r and r[0] is not None else 0
    # a plain appointment warms the officer to his lord; a swap moves nothing
    b0 = _opn(m3, m1)
    ld.office_granted(conn, m1, m3, "marshal", d0.toordinal() + 1)
    b1 = _opn(m3, m1)
    ld.office_granted(conn, m1, m3, "chancellor", d0.toordinal() + 2, swap=True)
    check("J.2b a plain appointment warms the officer to the lord; a swap does "
          "not", b1 > b0 and _opn(m3, m1) == b1,
          f"{b0} {b1} {_opn(m3, m1)} {kind_ids(conn, 'office_granted')} "
          f"{rows(conn, 'MATCH (c:Character {id: $c})-[r:KNOWS_DEED]->(d:Deed) WHERE d.kind = $k RETURN d.id, r.via', {'c': m3, 'k': 'office_granted'})}")
    # FEALTY
    f_before = set(kind_ids(conn, "oath_of_fealty"))
    f0 = len(kind_ids(conn, "oath_of_fealty"))
    ld.oath_of_fealty(conn, m2, m1, base + 600)
    ld.oath_of_fealty(conn, m2, m1, base + 700)
    check("J.3 oath_of_fealty mints ONE per day",
          len(kind_ids(conn, "oath_of_fealty")) == f0 + 1)
    # (ids are hashes, sorted by id: the new deed is the set difference, not [-1])
    did = sorted(set(kind_ids(conn, "oath_of_fealty")) - f_before)[-1]
    check("  vassal and lord are both in it",
          set(roles_of(conn, did).values()) >= {"lord"}
          and knows(conn, m2, did) and knows(conn, m1, did))
    # ILLNESS + NURSED via the physician (roll forced to a success)
    from db import temp_traits_engine as tte
    tte.add_temp_trait(conn, w1, "Ill", duration_minutes=1440, now_min=base,
                       source="probe")
    i0 = len(kind_ids(conn, "illness_survived"))
    s0 = len(kind_ids(conn, "nursed"))
    real = random.randint
    random.randint = lambda a, b: 100
    try:
        r = pe.treat_patient(conn, m1, w1, "Ill", base + 700)
    finally:
        random.randint = real
    check("J.4 a cured sickness mints illness_survived and nursed",
          r.get("success") and len(kind_ids(conn, "illness_survived")) == i0 + 1
          and len(kind_ids(conn, "nursed")) == s0 + 1, str(r))
    nd = kind_ids(conn, "nursed")[-1]
    check("  nursed: the carer and patient both know it",
          knows(conn, m1, nd) and knows(conn, w1, nd))
    tte.add_temp_trait(conn, w1, "Wounded", duration_minutes=1440, now_min=base,
                       source="probe")
    random.randint = lambda a, b: 100
    try:
        pe.treat_patient(conn, m1, w1, "Wounded", base + 800)
    finally:
        random.randint = real
    check("J.5 a wound mints neither",
          len(kind_ids(conn, "illness_survived")) == i0 + 1
          and len(kind_ids(conn, "nursed")) == s0 + 1)
    # sickbed recovery
    ld.illness_survived(conn, m2, base + 900)
    check("J.6 illness_survived is private to the sufferer",
          len(kind_ids(conn, "illness_survived")) == i0 + 2)
    # ONE illness, ONE deed: the sickbed and a physician's cure (or Feverish
    # beside Ill) on the same day cannot mint two; the ailment is concrete.
    ld.illness_survived(conn, w1, base + 1000, "the fever")
    ld.nursed(conn, m1, w1, base + 1000, "the fever")
    check("J.7 same soul, same day: still one illness_survived, one nursed",
          len(kind_ids(conn, "illness_survived")) == i0 + 2
          and len(kind_ids(conn, "nursed")) == s0 + 1)
    idd = kind_ids(conn, "illness_survived")
    fx = [str(deeds.get(conn, x).get("facts") or "") for x in idd]
    check("J.7b no deed names 'a sickness'", not any("a sickness" in f for f in fx))
    # NAMING SWEEP: a 12-day-old babe with no naming deed is named (dated its
    # seventh day), a replay adds none.
    conn.execute("MATCH (c:Character {id: $c}) SET c.dob = $d, c.is_noble = false",
                 {"c": m2, "d": d0 - datetime.timedelta(days=12)})
    n1 = len(kind_ids(conn, "naming"))
    relg._name_the_rest(conn, d0, set())
    n2 = len(kind_ids(conn, "naming"))
    relg._name_the_rest(conn, d0, set())
    check("J.8 a babe of 12 days with no naming is swept in, once",
          bool(deeds.get(conn, f"deed_naming_{m2}"))
          and n2 >= n1 + 1 and len(kind_ids(conn, "naming")) == n2)
    # PLAIN NAMING: an unwed mother stays on her own child's naming, even as
    # the player; an officiant who is also a parent keeps 'parent'.
    pid = one(conn, "MATCH (p:Character) WHERE 'Player' IN p.roles "
                    "RETURN p.id ORDER BY p.id LIMIT 1")
    if pid and pid[0] != w1 and pid[0] not in (m1, m2, m3):
        kid = m1
        ld.on_naming_plain(conn, kid, d0.toordinal(), officiant=pid[0],
                           parents=[pid[0]])
        nrl = roles_of(conn, f"deed_naming_{kid}")
        check("J.9 the player-mother stays 'parent' on her child's naming",
              nrl.get(pid[0]) == "parent"
              and knows_or_told(conn, pid[0], f"deed_naming_{kid}"), str(nrl))


def section_null(conn):
    print("\nI. Kuzu law 10")
    bad = 0
    for col in ("kind", "place_id", "fort_id", "county_id", "crime_key", "forum",
                "victim_id", "facts", "ref_id", "origin", "text", "since_text",
                "part_of", "punishment", "absolved_by"):
        bad += n_of(conn, f"MATCH (d:Deed) WHERE d.{col} IS NULL RETURN count(d)")
    check("no Deed string column is NULL", bad == 0, str(bad))
    bad = n_of(conn, "MATCH ()-[r:INVOLVED_IN]->() WHERE r.role IS NULL "
                     "OR r.text IS NULL RETURN count(r)")
    bad += n_of(conn, "MATCH ()-[r:KNOWS_DEED]->() WHERE r.via IS NULL "
                      "RETURN count(r)")
    check("no INVOLVED_IN / KNOWS_DEED string is NULL", bad == 0, str(bad))


# ---------------------------------------------------------------------------

def main():
    print("=== life deeds probe (Past as Deeds D3) ===")
    db = kuzu.Database(world_paths.db_file())
    conn = kuzu.Connection(db)
    try:
        je.configure(conn)
        de.ensure_schema(conn)
        deeds.configure(conn)
        lc.configure(conn)
        d0, m0 = de.game_clock(conn)
        check("the world has a clock", d0 is not None)
        set_clock(conn, d0, 9 * 60)
        base = de.now_abs(conn)
        fort, staff = best_fort(conn)
        check("a staffed fort", bool(fort), str(staff))
        adults = free_adults(conn)
        used = set()
        check("free adults of both sexes", len([a for a in adults
                                                 if a["g"] == "Male"]) >= 8
              and len([a for a in adults if a["g"] == "Female"]) >= 8,
              str(len(adults)))
        section_deaths(conn, base, fort)
        section_births(conn, d0, adults, used)
        section_weddings(conn, d0, adults, used, fort)
        section_rites(conn, d0, fort)
        section_titles(conn, d0)
        section_alliances(conn, d0)
        section_affairs(conn, d0, adults, used)
        section_span(conn, d0, fort)
        section_batch(conn, d0, adults, used)
        section_null(conn)
    finally:
        del conn
        db.close()
    finish()


if __name__ == "__main__":
    main()
