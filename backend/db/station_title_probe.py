"""
station_title_probe.py - STATION FOLLOWS THE TITLE (plans/station-follows-title.md, P6).

A role or pointer used to be stamped once and never move when a lord died,
was deposed, or a soul left a court. Now the title answers, and the two
pointers (council_of, serves_cid) move at the one door where titles move.

  A. AN NPC RULER DIES: his officers swear to the heir (who had no council),
     nobody is sworn to the corpse, ensure_council double-fills / mints
     nothing for the passed seats, the page passes (sex matches) or is freed,
     a mismatched attendant is freed, nobody serves the dead man. Doing it
     twice (kill again, hand over again, kill the heir the same day) is safe.
  B. THE PLAYER INHERITS: the dead man's officers are released, appointable,
     and the player's own council is untouched.
  C. DEPOSITION (war_engine._apply_term + titles.on_transferred): the loser is
     no ruler in is_ruler / station_kind / facade chips / schedule, his
     council is released; a lord who keeps a lesser title keeps his council.
  D. THE EMPTY SEAT: the player's stays empty until Appoint; an NPC's refills
     at once.
  E. THE GELD: a dead crown never issues it.
  F. THE SIEGE PIN: an invested leaguer pins the advance; a fallen one doesn't.
  G. THE BOOT REPAIR of a pre-fix orphan is idempotent.
  H. leave_court clears council_of even for a man holding a lesser office;
     a mere dismissal keeps it (he still holds that office).

Run through the runner (it hands this probe a pristine world copy):
    backend\\.venv\\Scripts\\python.exe backend\\db\\run_probes.py --probe station_title_probe
"""
import datetime
import json
import os
import sys

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))

if not os.environ.get("SOVEREIGN_WORLD_DIR"):
    print("REFUSING to run: SOVEREIGN_WORLD_DIR unset - use run_probes.py "
          "(the live world must never be opened by a probe).")
    sys.exit(2)
os.environ.setdefault("SOVEREIGN_NO_LLM", "1")
os.environ.setdefault("SOVEREIGN_ACCOST_P", "0")
os.environ.setdefault("SOVEREIGN_INTRO_DONE", "1")

PASSED, FAILED = [], []


def check(name, cond, detail=""):
    (PASSED if cond else FAILED).append(name)
    print(("PASS " if cond else "FAIL ") + name
          + (f" - {detail}" if detail and not cond else ""), flush=True)


def _rows(conn, q, p=None):
    res = conn.execute(q, p or {})
    out = []
    while res.has_next():
        out.append(res.get_next())
    return out


def _one(conn, q, p=None):
    r = _rows(conn, q, p)
    return r[0] if r else None


ALIVE = "coalesce(c.is_dead, false) = false"


def sworn_to(conn, lord):
    """Living souls whose council_of names `lord`, sorted."""
    return [r[0] for r in _rows(
        conn, f"MATCH (c:Character) WHERE coalesce(c.council_of, '') = $l AND {ALIVE} "
              "RETURN c.id ORDER BY c.id", {"l": lord})]


def serving(conn, lord):
    return [r[0] for r in _rows(
        conn, f"MATCH (c:Character) WHERE coalesce(c.serves_cid, '') = $l AND {ALIVE} "
              "RETURN c.id ORDER BY c.id", {"l": lord})]


def council_of_of(conn, cid):
    r = _one(conn, "MATCH (c:Character {id: $c}) RETURN coalesce(c.council_of, '')", {"c": cid})
    return r[0] if r else None


def serves_of(conn, cid):
    r = _one(conn, "MATCH (c:Character {id: $c}) RETURN coalesce(c.serves_cid, '')", {"c": cid})
    return r[0] if r else None


def roles_of(conn, cid):
    r = _one(conn, "MATCH (c:Character {id: $c}) RETURN c.roles", {"c": cid})
    return [str(x) for x in (r[0] or [])] if r else []


def alive_(conn, cid):
    r = _one(conn, "MATCH (c:Character {id: $c}) RETURN coalesce(c.is_dead, false)", {"c": cid})
    return bool(r) and not r[0]


def main_():
    import main as m
    conn = m.conn
    from db import council_engine as ce
    from db import death_engine as de
    from db import dungeon as dg
    from db import diplomacy as dp
    from db import finance_engine as fe
    from db import lieges as lg
    from db import officer_missions as om
    from db import outfit_store as os_
    from db import schedule_model as sm
    from db import titles as tt
    from db import war_engine as we
    from db import household_generator as hg
    from db.placeholder_generator import insert_placeholder_char
    from db.roster import fort_tree_ids
    import player_api as papi
    dg.ensure_schema(conn)
    hg._ensure_serves_column(conn)

    pid = dp.player_id(conn)
    day = ce._today_ord(conn)
    today = datetime.date.fromordinal(day)
    check("0. substrate: a player", bool(pid))
    if not pid:
        return

    # ----------------------------------------------------------- the cast
    held = {}
    for cid, tid, tier, law in _rows(
            conn, "MATCH (c:Character)-[:HOLDS_TITLE]->(t:TitleNode) "
                  f"WHERE {ALIVE} AND NOT 'Player' IN c.roles "
                  "RETURN c.id, t.id, t.tier, t.succession_law ORDER BY c.id, t.id"):
        held.setdefault(cid, []).append((tid, tier, law))
    tier_rank = de.TIER_ORDER

    def top_of(cid):
        return max(held[cid], key=lambda x: tier_rank.get(x[1], 0))

    def heir_of(cid):
        _t, _tier, law = top_of(cid)
        for c in de.line_of_succession(conn, cid, law):
            if c == cid:
                continue
            r = _one(conn, "MATCH (c:Character {id: $c}) "
                           f"WHERE {ALIVE} RETURN c.id, 'Player' IN c.roles", {"c": c})
            if r:
                return None if r[1] else c
            break
        return None

    npc_rulers = [c for c in sorted(held) if len(sworn_to(conn, c)) >= 3]
    a_ruler = a_heir = None
    for c in npc_rulers:
        h = heir_of(c)
        if h and h not in held and not sworn_to(conn, h):
            a_ruler, a_heir = c, h
            break
    check("0.1 substrate: an NPC ruler with a council and an heir with none",
          bool(a_ruler), f"{len(npc_rulers)} rulers with councils")
    if not a_ruler:
        return

    def mint(tag, age, gender, roles):
        cid = f"ch_stn{tag}"
        dob = today.replace(year=today.year - age, day=1)
        insert_placeholder_char(conn, cid, f"Probe {tag.capitalize()}", dob,
                                gender, roles=list(roles))
        return cid

    # ===================================================== A. a ruler dies
    print("\nA. an NPC ruler dies")
    heir_sex = _one(conn, "MATCH (c:Character {id: $c}) RETURN c.gender", {"c": a_heir})[0]
    want_role = "Handmaid" if heir_sex == "Female" else "Page"
    wrong_role = "Page" if want_role == "Handmaid" else "Handmaid"
    for p in serving(conn, a_heir):                    # the heir is unattended
        conn.execute("MATCH (c:Character {id: $c}) SET c.serves_cid = ''", {"c": p})
    page = mint("page", 12, "Female" if want_role == "Handmaid" else "Male", [want_role])
    odd = mint("odd", 12, "Male" if want_role == "Handmaid" else "Female", [wrong_role])
    for p in (page, odd):
        conn.execute("MATCH (c:Character {id: $c}) SET c.serves_cid = $s", {"c": p, "s": a_ruler})
    officers = [c for c in sworn_to(conn, a_ruler) if c != a_heir]
    r = de.kill(conn, a_ruler, "illness")
    succ = r["successions"] if r else []
    heir = succ[0]["successor_id"] if succ else None
    check("A.1 the kill succeeded and crowned the heir on record",
          bool(r) and heir == a_heir, f"{heir} vs {a_heir}")
    check("A.2 every former officer is now sworn to the heir",
          bool(officers) and all(council_of_of(conn, o) == heir for o in officers),
          str({o: council_of_of(conn, o) for o in officers}))
    check("A.3 nobody living is sworn to the dead man",
          sworn_to(conn, a_ruler) == [], str(sworn_to(conn, a_ruler)))
    check("A.4 the heir's council is exactly the dead man's men",
          sworn_to(conn, heir) == sorted(officers), f"{sworn_to(conn, heir)} vs {sorted(officers)}")
    seat_before = {s: om.seat_holder(conn, heir, s) for s in ce.SEATS}
    pop_before = _one(conn, "MATCH (c:Character) RETURN count(c)")[0]
    made = ce.ensure_council(conn, heir)
    sworn_after = sworn_to(conn, heir)
    dup = []
    for s in ce.SEATS:
        toks = om._seat_tokens(conn, heir, s)
        holders = [c for c in sworn_after
                   if any(str(x).strip().lower() in toks for x in roles_of(conn, c))]
        if len(holders) > 1:
            dup.append((s, holders))
    check("A.5 ensure_council double-fills no seat", not dup, str(dup))
    filled = {s for s, h in seat_before.items() if h}
    check("A.6 ...mints no one for a seat a passed officer already filled",
          all(str(role).lower() not in filled for role, _c in made)
          and all(seat_before[s] == om.seat_holder(conn, heir, s) for s in filled)
          and _one(conn, "MATCH (c:Character) RETURN count(c)")[0] - pop_before == len(made),
          f"made={made} filled={filled}")
    check("A.7 the dead man's page is the heir's (matching sex, no attendant) or freed",
          serves_of(conn, page) in (heir, ""), serves_of(conn, page))
    check("A.8 an attendant of the wrong sex for the heir is freed, never kept",
          serves_of(conn, odd) == "", serves_of(conn, odd))
    check("A.9 nobody living serves the dead man", serving(conn, a_ruler) == [],
          str(serving(conn, a_ruler)))
    check("A.10 the heir has at most one attendant (nothing doubled)",
          len(serving(conn, heir)) <= 1, str(serving(conn, heir)))
    # Doing it twice.
    snap = {c: council_of_of(conn, c) for c in officers}
    again = de.kill(conn, a_ruler, "illness")
    p2, r2 = ce.on_lord_gone(conn, a_ruler, heir)
    check("A.11 killing the dead man again is a no-op", again is None)
    check("A.12 handing his council over again moves nobody",
          (p2, r2) == (0, 0) and snap == {c: council_of_of(conn, c) for c in officers},
          f"{(p2, r2)}")
    # The heir dies the same day: the council goes on, to nobody dead.
    heir2 = de.kill(conn, heir, "illness")
    check("A.13 the new lord dying the same day is handled", bool(heir2), str(heir2)[:80])
    check("A.14 nobody living is sworn to either corpse or serves either",
          sworn_to(conn, heir) == [] and sworn_to(conn, a_ruler) == [],
          f"{sworn_to(conn, heir)} {sworn_to(conn, a_ruler)}")
    check("A.15 ...every officer is sworn to a LIVING lord or to none",
          all(council_of_of(conn, o) == "" or alive_(conn, council_of_of(conn, o))
              for o in officers if alive_(conn, o)),
          str({o: council_of_of(conn, o) for o in officers}))
    check("A.16 ...and no page serves either corpse",
          serving(conn, heir) == [] and serving(conn, a_ruler) == [],
          f"{serving(conn, heir)} {serving(conn, a_ruler)}")

    # ================================================ B. the player inherits
    print("\nB. the player inherits")
    b_ruler = next((c for c in sorted(held) if c not in (a_ruler, heir) and alive_(conn, c)
                    and len(sworn_to(conn, c)) >= 2), None)
    check("B.0 substrate: a second NPC ruler with officers", bool(b_ruler))
    if b_ruler:
        b_off = sworn_to(conn, b_ruler)
        pl_seats = {s: om.seat_holder(conn, pid, s) for s in ce.SEATS}
        pl_sworn = sworn_to(conn, pid)
        # Arranged: the real path needs a death with the player as heir; the
        # hand-over is the very call death_engine makes post-commit.
        passed, released = ce.on_lord_gone(conn, b_ruler, pid)
        check("B.1 the dead man's officers are released (council_of '')",
              passed == 0 and released == len(b_off)
              and all(council_of_of(conn, o) == "" for o in b_off),
              f"{passed}/{released} {[council_of_of(conn, o) for o in b_off]}")
        seat_toks = {t for s in ce.SEATS for t in om._seat_tokens(conn, b_ruler, s)}
        check("B.2 their seat roles are gone", all(
            not ({x.lower() for x in roles_of(conn, o)} & seat_toks) for o in b_off),
            str({o: roles_of(conn, o) for o in b_off}))
        check("B.3 the player's own council is unchanged",
              pl_seats == {s: om.seat_holder(conn, pid, s) for s in ce.SEATS}
              and pl_sworn == sworn_to(conn, pid), str(pl_seats))
        # Appointable: one living under the player's roof (staged by moving him).
        fort = ce._ruler_seat(conn, pid)
        room = sorted(fort_tree_ids(conn, fort))[0] if fort else None
        cand = b_off[0]                      # a sitting officer is an adult
        if cand and room:
            conn.execute("MATCH (c:Character {id: $c})-[r:LOCATED_IN]->() DELETE r", {"c": cand})
            conn.execute("MATCH (c:Character {id: $c}), (l:LocationNode {id: $l}) "
                         "CREATE (c)-[:LOCATED_IN]->(l)", {"c": cand, "l": room})
            ids = {c["cid"] for c in ce.appoint_candidates(
                conn, pid, "spymaster", cap=10 ** 6)["candidates"]}
            check("B.4 a released officer under the player's roof is a candidate", cand in ids,
                  f"{cand} not in {sorted(ids)[:8]}")
            res = ce.appoint(conn, pid, "spymaster", cand)
            check("B.5 ...and Appoint seats him on the PLAYER's council",
                  res.get("ok") and om.seat_holder(conn, pid, "spymaster") == cand
                  and council_of_of(conn, cand) == pid, str(res))
        else:
            check("B.4 substrate: an adult officer and a court room to stage appointability",
                  False, f"cand={cand} room={room}")

    # ========================================================= C. deposition
    print("\nC. deposition")
    used = {a_ruler, heir, b_ruler}
    c_ruler = next((c for c in sorted(held) if alive_(conn, c) and c not in used
                    and len(held[c]) == 1 and len(sworn_to(conn, c)) >= 1), None)
    nobles = [r[0] for r in _rows(
        conn, "MATCH (c:Character) WHERE " + ALIVE + " AND NOT 'Player' IN c.roles "
              "AND c.is_noble = true AND NOT (c)-[:HOLDS_TITLE]->(:TitleNode) "
              "RETURN c.id ORDER BY c.id")]
    claimant = nobles[0] if nobles else None
    check("C.0 substrate: a one-title NPC ruler with officers, and a landless claimant",
          bool(c_ruler and claimant), f"{c_ruler} {claimant}")
    if c_ruler and claimant:
        used.add(c_ruler)
        ctid, ctier, _l = held[c_ruler][0]
        stored = roles_of(conn, c_ruler)
        offs = sworn_to(conn, c_ruler)
        conn.execute("MATCH (g:GameState) SET g.current_time = 600")      # 10:00
        ctrl = sm.resolve_schedule(conn, c_ruler)
        check("C.1 control: the sitting lord holds court at ten",
              bool(ctrl) and ctrl["activity"] == "Holding court", str(ctrl))
        check("C.2 control: he is a ruler by title, station 'ruler'",
              lg.is_ruler(conn, c_ruler)
              and os_.station_kind(True, stored, lg.top_tier_of(conn, c_ruler)) == "ruler")
        war = {"attacker_title": "t_probe_atk", "defender_title": ctid, "goal_title": ctid,
               "claimant_cid": claimant}
        conn.execute("BEGIN TRANSACTION")
        applied = we._apply_term(conn, war, "attacker", {"op": "transfer_title"}, day)
        conn.execute("COMMIT")
        desc = (applied or {}).get("_deed")
        check("C.3 the term transferred the title", bool(desc) and desc["from_cid"] == c_ruler
              and lg.holder_of(conn, ctid) == claimant, str(applied))
        tt.on_transferred(conn, desc)
        stored_after = roles_of(conn, c_ruler)
        check("C.4 the loser still carries the stale Ruler/tier stamps (the bug's habitat)",
              stored_after == stored, f"{stored} -> {stored_after}")
        check("C.5 he is no ruler: is_ruler False, no tier",
              not lg.is_ruler(conn, c_ruler) and lg.top_tier_of(conn, c_ruler) is None)
        kind = os_.station_kind(True, stored_after, lg.top_tier_of(conn, c_ruler))
        check("C.6 station_kind with his stored roles is not 'ruler'", kind != "ruler", kind)
        chips = papi._facade_roles(stored_after, c_ruler, None,
                                   tiers=lg.top_tiers_of(conn, [c_ruler]))
        bad = {"ruler", "king", "duke", "count", "emperor", "baron", "liege"}
        check("C.7 his facade chips carry no Ruler/tier/Liege chip",
              not (bad & {str(x).lower() for x in chips}), str(chips))
        if papi._conn is not None:
            chips2 = papi._facade_roles(stored_after, c_ruler, None)
            check("C.7b ...also on the dossier path (tier fetched alone)",
                  not (bad & {str(x).lower() for x in chips2}), str(chips2))
        sch = sm.resolve_schedule(conn, c_ruler)
        check("C.8 he does not hold court any more at ten",
              not sch or sch["activity"] != "Holding court", str(sch))
        check("C.9 his council is released (nobody sworn; officers free)",
              sworn_to(conn, c_ruler) == [] and all(council_of_of(conn, o) == "" for o in offs),
              str(sworn_to(conn, c_ruler)))
        check("C.10 the new holder is the ruler now",
              lg.is_ruler(conn, claimant) and lg.top_tier_of(conn, claimant) == ctier)
        pa, ra = ce.on_lord_gone(conn, c_ruler, None)
        check("C.11 the release ran once: a second pass touches nobody", (pa, ra) == (0, 0))
    # A lord of two titles who loses only the original one. The world keeps no
    # NPC lord of two titles, so one is arranged through the title door
    # (titles.transfer): a lesser-or-equal title of another living lord (never
    # an actor of this probe) is given to a ruler with a council.
    claimant2 = nobles[1] if len(nobles) > 1 else None
    two = gift = None
    for c in sorted(held):
        if c in used or not alive_(conn, c) or len(held[c]) != 1 or not sworn_to(conn, c):
            continue
        t0, tier0, _l = held[c][0]
        for o in sorted(held):
            if o in used or o == c or o == claimant or not alive_(conn, o):
                continue
            for (t1, tier1, _l1) in sorted(held[o], key=lambda x: (tier_rank.get(x[1], 0), x[0])):
                if tier_rank.get(tier1, 0) <= tier_rank.get(tier0, 0):
                    two, gift = c, (t1, tier1)
                    break
            if gift:
                break
        if gift:
            break
    check("C.12 substrate: a council ruler, a lesser title to give him, a second claimant",
          bool(two and gift and claimant2), f"{two} {gift} {claimant2}")
    if two and gift and claimant2:
        top = held[two][0]
        conn.execute("BEGIN TRANSACTION")
        tt.transfer(conn, gift[0], two, "probe", day)
        conn.execute("COMMIT")
        offs2 = sworn_to(conn, two)
        check("C.13 arranged: he holds two titles", len(
            [1 for _ in _rows(conn, "MATCH (c:Character {id: $c})-[:HOLDS_TITLE]->(t:TitleNode) "
                                    "RETURN t.id", {"c": two})]) == 2)
        war = {"attacker_title": "t_probe_atk", "defender_title": top[0], "goal_title": top[0],
               "claimant_cid": claimant2}
        conn.execute("BEGIN TRANSACTION")
        applied = we._apply_term(conn, war, "attacker", {"op": "transfer_title"}, day)
        conn.execute("COMMIT")
        tt.on_transferred(conn, (applied or {}).get("_deed"))
        check("C.14 he keeps ruling, of the title he still holds",
              lg.is_ruler(conn, two) and lg.top_tier_of(conn, two) == gift[1],
              f"{lg.top_tier_of(conn, two)} vs {gift[1]}")
        check("C.15 ...and keeps his council",
              sworn_to(conn, two) == offs2 and bool(offs2), f"{sworn_to(conn, two)} vs {offs2}")
        check("C.16 ...and still holds court at ten",
              (sm.resolve_schedule(conn, two) or {}).get("activity") == "Holding court")

    # ========================================================= D. empty seat
    print("\nD. the empty seat")
    ce.ensure_council(conn, pid)
    stew = om.seat_holder(conn, pid, "steward")
    r = ce.dismiss_officer(conn, pid, "steward")
    n0 = _one(conn, "MATCH (c:Character) RETURN count(c)")[0]
    made = ce.ensure_council(conn, pid)
    check("D.1 the player dismisses his steward: the seat is empty",
          r.get("ok") and bool(stew) and om.seat_holder(conn, pid, "steward") == "", str(r))
    check("D.2 ensure_council mints nothing for the player and the seat stays empty",
          made == [] and om.seat_holder(conn, pid, "steward") == ""
          and _one(conn, "MATCH (c:Character) RETURN count(c)")[0] == n0, str(made))
    check("D.3 the dismissal line says the seat waits for him",
          any("until you name" in x for x in r.get("lines", [])), str(r.get("lines")))
    res = ce.appoint(conn, pid, "steward", stew)
    check("D.4 Appoint fills it", res.get("ok") and om.seat_holder(conn, pid, "steward") == stew,
          str(res))
    # A marshal who IS the deterministic mint of (ruler, role) would be found
    # 'already minted' and seated again by ensure_council (council_engine.
    # _mint_officer keys the id on ruler + role; only ruler_ai's salted
    # mint_replacement draws a new man, macro-economy M4). A world forged
    # by ensure_council (northwatchmoor) seats those, so the fixture takes a
    # ruler whose marshal came another way - the law under test is that the
    # emptied seat refills at once with another man.
    # ...and a ruler whose nepotism roll for the seat fails, else the same
    # dismissed kinsman is the first pick of the kin pool and sits again.
    import zlib
    from db.religion import h01

    def _is_det_mint(ruler, cid):
        k = f"council|{ruler}|Marshal"
        return cid == (f"ch_{zlib.crc32(k.encode()) & 0xFFFFFFFF:08x}"
                       f"{zlib.crc32((k + '|salt').encode()) & 0xFFFF:04x}")
    n_cands = [c for c in sorted(held) if alive_(conn, c) and c not in (a_ruler, heir)
               and om.seat_holder(conn, c, "marshal")]
    n_clean = [c for c in n_cands
               if not _is_det_mint(c, om.seat_holder(conn, c, "marshal"))
               and h01(f"nepotism|{c}|Marshal") >= ce._NEPOTISM_P]
    n_ruler = (n_clean or n_cands or [None])[0]
    if n_ruler:
        mar = om.seat_holder(conn, n_ruler, "marshal")
        r = ce.dismiss_officer(conn, n_ruler, "marshal")
        made = ce.ensure_council(conn, n_ruler)
        new = om.seat_holder(conn, n_ruler, "marshal")
        check("D.5 an NPC ruler's emptied seat refills at once, with another man",
              r.get("ok") and bool(new) and new != mar
              and any(str(role).lower() == "marshal" for role, _c in made), f"{r} {made}")
    else:
        check("D.5 substrate: an NPC ruler with a marshal", False)

    # ============================================================ E. the geld
    print("\nE. the geld")
    _p, p_top, l_top, l_holder = fe._player_top_and_liege(conn)
    if not (l_top and l_holder) and p_top:
        # The player answers to no one in this world: set a crown over him (a
        # de facto edge, as world-gen and war make them) so the case can run.
        crown = next(((top_of(h)[0], h) for h in sorted(held)
                      if alive_(conn, h) and h not in (a_ruler, heir)
                      and top_of(h)[0] != p_top), None)
        if crown:
            conn.execute("MATCH (t:TitleNode {id: $t})-[r:DE_FACTO_VASSAL_OF]->(:TitleNode) DELETE r",
                         {"t": p_top})
            conn.execute("MATCH (t:TitleNode {id: $t}), (l:TitleNode {id: $l}) "
                         "CREATE (t)-[:DE_FACTO_VASSAL_OF]->(l)", {"t": p_top, "l": crown[0]})
            conn.execute("MATCH (t:TitleNode {id: $t}) SET t.independent_since = 0", {"t": p_top})
            print("NOTE E: the player had no liege; a DE_FACTO crown was set over him", flush=True)
            _p, p_top, l_top, l_holder = fe._player_top_and_liege(conn)
    check("E.0 substrate: a living lord over the player", bool(l_top and l_holder),
          f"{l_top} {l_holder}")
    if l_top and l_holder:
        k = de.kill(conn, l_holder, "illness")
        succ_of = {s["title_id"]: s["successor_id"] for s in (k or {}).get("successions", [])}
        _p, _t, l_top2, l_holder2 = fe._player_top_and_liege(conn)
        check("E.1 the geld is still assessed to the realm's top title", l_top2 == l_top,
              f"{l_top2} vs {l_top}")
        check("E.2 the geld holder is the living successor or None, never the dead king",
              l_holder2 != l_holder and (l_holder2 is None or alive_(conn, l_holder2))
              and l_holder2 == succ_of.get(l_top, l_holder2),
              f"{l_holder2} (dead {l_holder}, succ {succ_of})")

    # ======================================================= F. the siege pin
    print("\nF. the siege pin")
    goal = next((r[0] for r in _rows(
        conn, "MATCH (t:TitleNode)-[:CAPITAL_LOCATION]->(l:LocationNode) "
              "WHERE t.tier = 'Count' RETURN t.id ORDER BY t.id") if we._county_fort(conn, r[0])),
        None)
    X = "loc_probe_siege_target"
    host_a, host_d = {"side": "attacker"}, {"side": "defender"}
    sieged = {"goal_title": goal, "detail": json.dumps({"siege": {"invest_day": 1, "target_loc": X}})}
    fallen = {"goal_title": goal, "detail": json.dumps(
        {"siege": {"invest_day": 1, "fallen_day": 9, "target_loc": X}})}
    plain = {"goal_title": goal, "detail": ""}
    adv = {"kind": "advance"}
    check("F.0 substrate: a county with a fort", bool(goal))
    check("F.1 an invested siege pins the advance to the leaguer's target",
          we.order_dest(conn, sieged, host_a, adv) == X, we.order_dest(conn, sieged, host_a, adv))
    check("F.2 ...even for an order that names no place (the king died, orders rewritten)",
          we.order_dest(conn, sieged, host_a, {"kind": "advance", "target_loc": ""}) == X)
    check("F.3 a fallen siege no longer pins it: the goal's fort",
          we.order_dest(conn, fallen, host_a, adv) == we._county_fort(conn, goal) != X)
    check("F.4 no siege at all: the goal's fort",
          we.order_dest(conn, plain, host_a, adv) == we._county_fort(conn, goal))
    check("F.5 an order that names its own place still wins",
          we.order_dest(conn, sieged, host_a, {"kind": "advance", "target_loc": "loc_named"})
          == "loc_named")
    check("F.6 the defender relieves the leaguered fort while it stands, not after",
          we.order_dest(conn, sieged, host_d, {"kind": "relieve"}) == X
          and we.order_dest(conn, fallen, host_d, {"kind": "relieve"}) is None)

    # ===================================================== G. the boot repair
    print("\nG. the boot repair of an old save")
    dead_lord = a_ruler
    orphan = next((r[0] for r in _rows(
        conn, "MATCH (c:Character) WHERE " + ALIVE + " AND NOT 'Player' IN c.roles "
              "AND coalesce(c.council_of, '') = '' RETURN c.id ORDER BY c.id LIMIT 1")), None)
    opage = mint("opage", 11, "Male", ["Page"])
    conn.execute("MATCH (c:Character {id: $c}) SET c.council_of = $l, c.roles = $r",
                 {"c": orphan, "l": dead_lord, "r": roles_of(conn, orphan) + ["Chancellor"]})
    conn.execute("MATCH (c:Character {id: $c}) SET c.serves_cid = $l", {"c": opage, "l": dead_lord})
    check("G.0 the orphan is manufactured (a living soul sworn to a corpse, a page serving it)",
          not alive_(conn, dead_lord) and council_of_of(conn, orphan) == dead_lord
          and serves_of(conn, opage) == dead_lord)
    n1 = de.repair_lost_households(conn)
    check("G.1 the repair handled the lost lord(s)", n1 >= 1, str(n1))
    check("G.2 the officer no longer names the dead lord", council_of_of(conn, orphan) != dead_lord,
          council_of_of(conn, orphan))
    check("G.3 ...and is sworn to a living lord or to none",
          council_of_of(conn, orphan) == "" or alive_(conn, council_of_of(conn, orphan)))
    check("G.4 the page no longer serves the dead",
          serves_of(conn, opage) != dead_lord
          and (serves_of(conn, opage) == "" or alive_(conn, serves_of(conn, opage))),
          serves_of(conn, opage))
    snap = (council_of_of(conn, orphan), serves_of(conn, opage))
    n2 = de.repair_lost_households(conn)
    check("G.5 a second run is idempotent: nothing left to hand over", n2 == 0, str(n2))
    check("G.6 ...and it changed nothing",
          snap == (council_of_of(conn, orphan), serves_of(conn, opage)))
    left = _rows(conn, "MATCH (c:Character), (l:Character) WHERE " + ALIVE
                 + " AND coalesce(c.council_of,'') <> '' AND l.id = c.council_of "
                   "AND coalesce(l.is_dead, false) RETURN c.id, l.id ORDER BY c.id")
    check("G.7 no living soul in the world is sworn to a corpse", not left, str(left[:5]))
    left = _rows(conn, "MATCH (c:Character), (l:Character) WHERE " + ALIVE
                 + " AND coalesce(c.serves_cid,'') <> '' AND l.id = c.serves_cid "
                   "AND coalesce(l.is_dead, false) "
                   "AND ('Page' IN c.roles OR 'Handmaid' IN c.roles) RETURN c.id, l.id ORDER BY c.id")
    check("G.8 no living page serves a corpse", not left, str(left[:5]))

    # ===================================================== H. leaving a court
    print("\nH. leave_court")
    h_ruler = next((c for c in sorted(held) if alive_(conn, c) and c not in (a_ruler, heir)
                    and len({om.seat_holder(conn, c, s_) for s_ in ce.SEATS} - {""}) >= 2), None)
    check("H.0 substrate: a living NPC ruler with two seated officers", bool(h_ruler))
    if h_ruler:
        seated = [(s_, om.seat_holder(conn, h_ruler, s_)) for s_ in ce.SEATS]
        seated = [(s_, c_) for s_, c_ in seated if c_]
        x, y = seated[0][1], seated[-1][1]
        for cid in (x, y):
            conn.execute("MATCH (c:Character {id: $c}) SET c.roles = $r",
                         {"c": cid, "r": roles_of(conn, cid) + ["Seneschal"]})
        seat_x = next((s for s in ce.SEATS if om.seat_holder(conn, h_ruler, s) == x), None)
        seat_y = next((s for s in ce.SEATS if om.seat_holder(conn, h_ruler, s) == y), None)
        check("H.1 substrate: both officers hold a seat", bool(seat_x and seat_y))
        if seat_x:
            ce.dismiss_officer(conn, h_ruler, seat_x, insult=False)
            check("H.2 put out of his seat but holding the Seneschal's office: still sworn",
                  council_of_of(conn, x) == h_ruler, council_of_of(conn, x))
        ce.leave_court(conn, y)
        check("H.3 leave_court: he walked away - council_of cleared though he held an office",
              council_of_of(conn, y) == "", council_of_of(conn, y))
        check("H.4 ...his seat and his lesser office are off his roles",
              not any(r.lower() in ("seneschal", seat_y or "-") for r in roles_of(conn, y)),
              str(roles_of(conn, y)))
        check("H.5 ...he holds no seat of that court",
              seat_y is None or om.seat_holder(conn, h_ruler, seat_y) != y)
        check("H.6 leaving twice is harmless", ce.leave_court(conn, y) == [])

    # ============================================ I. Argon's diff review (10-19)
    print("\nI. a councillor who comes to rule; a released steward's snapshot")
    i_cands = [c for c in sorted(held) if alive_(conn, c)
               and c not in (a_ruler, heir, h_ruler) and sworn_to(conn, c)]
    i_ruler = i_cands[0] if i_cands else None
    i_off = sworn_to(conn, i_ruler)[0] if i_ruler else None
    i_title = next((t[0] for c, ts in sorted(held.items())
                    if c not in (i_ruler, i_off) and alive_(conn, c)
                    for t in sorted(ts)
                    if tt._holder(conn, t[0]) == c), None) if i_ruler else None
    check("I.0 substrate: a ruler, one of his officers, a title to give him",
          bool(i_ruler and i_off and i_title))
    if i_ruler and i_off and i_title:
        desc = tt.transfer(conn, i_title, i_off, "probe", day)
        tt.on_transferred(conn, desc)
        check("I.1 a councillor granted a title leaves his lord's council",
              council_of_of(conn, i_off) == "", council_of_of(conn, i_off))
        check("I.2 ...and is a ruler now", lg.is_ruler(conn, i_off))
    j_cands = [c for c in sorted(held) if alive_(conn, c)
               and c not in (a_ruler, heir, h_ruler, i_ruler) and sworn_to(conn, c)]
    j_ruler = j_cands[0] if j_cands else None
    if j_ruler:
        j_off = sworn_to(conn, j_ruler)[0]
        st = fe._load_state(conn)
        st.setdefault("steward", {})["title_probe_snap"] = {"cid": j_off}
        fe._save_state(conn, st)
        ce.on_lord_gone(conn, j_ruler, None)
        snap = (fe._load_state(conn).get("steward") or {}).get("title_probe_snap")
        check("I.3 a released officer's steward snapshot is dropped (no ex-steward walks up)",
              snap is None, str(snap))
    else:
        check("I.3 substrate: another NPC ruler with officers", False)


if __name__ == "__main__":
    try:
        main_()
    except Exception:
        import traceback
        traceback.print_exc()
        FAILED.append("crashed")
    print(f"\n{len(PASSED)} passed, {len(FAILED)} failed")
    if FAILED:
        print("FAILED: " + ", ".join(FAILED))
    sys.exit(1 if FAILED else 0)
