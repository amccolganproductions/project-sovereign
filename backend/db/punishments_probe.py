"""
punishments_probe.py - PUNISHMENTS THAT MARK (Crimes & Punishment C9), backend.

Run through the runner (it hands this probe a pristine world copy):
    backend/.venv/Scripts/python.exe backend/db/run_probes.py --probe punishments_probe

Sections:
  A. the station rule - a commoner's menu carries the stocks / the lash (the
                 brand only for a thief twice guilty); a noble's and the
                 player's never do; apply_doom refuses them too; banishment is
                 any station's but never the player's
  B. the stocks  - the soul is set on the town's green for STOCKS_MIN, the
                 townsfolk learn the deed via 'moot', the clock opens them
  C. the lash    - health -25 (floor 10), a Wounded temp trait that cannot
                 fester to death, the moot's people learn
  D. the brand   - a permanent visible trait, appended once, idempotent
  E. banishment  - severed from home and bed, parked in ANOTHER county, no
                 wolf's head; never the player
  F. the die     - the moot's keyed die picks the corporal doom for a guilty
                 commoner (stocks, the lash, the brand for a thief twice
                 guilty) and never for a noble
  G. the public hanging - the player's rope waits in the cell, the beat is
                 minted for the next dawn on the green, the kill is through
                 the one gate (cause 'execution') and the green learns; the
                 arithmetic courts' rope stays immediate
  H. the pardon  - the chip stands until the beat fires; resolving it drops
                 the beat and opens the cell
  I. N daily passes == one N-day jump for the dawn's rope
  J. infamy      - a read: rises with the unabsolved shameful deeds a viewer
                 knows, falls when they are absolved
  K. the hall    - the lord's parley chips carry the new dooms and perform
                 them
"""
import datetime
import json
import os
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.dirname(HERE))
os.environ.setdefault("SOVEREIGN_NO_LLM", "1")

import kuzu  # noqa: E402
from db import probe_fixtures  # noqa: E402
from db import world_paths  # noqa: E402
from db import justice_model as jm  # noqa: E402
from db import justice_engine as je  # noqa: E402
from db import punishments as pun  # noqa: E402
from db import deeds  # noqa: E402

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


# ---------------------------------------------------------------------------
# fixtures
# ---------------------------------------------------------------------------

def _soul(conn, cid, gold=0, noble=False, health=100, traits=None,
          at=None, oft=0):
    conn.execute("MATCH (c:Character {id: $id}) DETACH DELETE c", {"id": cid})
    probe_fixtures.create_cypher(conn, "CREATE (c:Character {id: $id, name: $id, gold: $g, "
                 "health: $h})", {"id": cid, "g": int(gold),
                                  "h": int(health)})
    if noble:
        conn.execute("MATCH (c:Character {id: $id}) SET c.is_noble = true",
                     {"id": cid})
    if traits is not None:
        conn.execute("MATCH (c:Character {id: $id}) SET c.visible_traits = $t",
                     {"id": cid, "t": list(traits)})
    if oft:
        conn.execute("MATCH (c:Character {id: $id}) SET c.oft_guilty = $o",
                     {"id": cid, "o": int(oft)})
    if at:
        conn.execute("MATCH (c:Character {id: $id}), (l:LocationNode "
                     "{id: $l}) CREATE (c)-[:LOCATED_IN]->(l)",
                     {"id": cid, "l": at})


def _where(conn, cid):
    row = _one(conn, "MATCH (c:Character {id: $id})-[:LOCATED_IN]->"
                     "(l:LocationNode) RETURN l.id", {"id": cid})
    return row[0] if row else None


def _county_of_place(conn, pid):
    return je.county_of(conn, pid) if pid else ""


def _case(conn, key, crime, who, county, minted=1440 * 400, victim="",
          accuser="", court="hall", state="accused", detail=None):
    conn.execute("MATCH (k:CaseNode {id: $id}) DELETE k", {"id": f"case_{key}"})
    cid = je.mint_case(conn, key, crime, accused_id=who, victim_id=victim,
                       accuser_id=accuser, county_id=county, court=court,
                       minted_minute=minted, state=state, detail=detail or {})
    return je.case_of(conn, cid)


def _towns(conn):
    """[(county, town)] for counties that have one, by id."""
    out = []
    for (cty,) in _rows(conn, "MATCH (c:LocationNode) WHERE c.type = "
                              "'County' RETURN c.id ORDER BY c.id"):
        t = pun._town_of(conn, cty)
        if t:
            out.append((cty, t[0]))
    return out


def _doom_of(conn, case_id):
    c = je.case_of(conn, case_id)
    return (c["detail_obj"].get("doom") or {}) if c else {}


# ---------------------------------------------------------------------------
# A. the station rule
# ---------------------------------------------------------------------------

def section_a(conn, county, pid):
    print("\nA. the station rule")
    _soul(conn, "probe_pn_a_com")
    _soul(conn, "probe_pn_a_lord", noble=True)
    _soul(conn, "probe_pn_a_thief", oft=1)
    com = _case(conn, "pn_a_com", "theft", "probe_pn_a_com", county)
    lord = _case(conn, "pn_a_lord", "theft", "probe_pn_a_lord", county,
                 court="shire")
    thief = _case(conn, "pn_a_thief", "theft", "probe_pn_a_thief", county)
    menu = je.dooms_for(com, conn)
    check("a commoner's theft may draw the stocks and the lash",
          "doom_stocks" in menu and "doom_flog" in menu, str(menu))
    check("...the brand only for a thief twice guilty (oft_guilty 0: no)",
          "doom_brand" not in menu, str(menu))
    check("...and the thief with oft_guilty 1 is offered the brand",
          "doom_brand" in je.dooms_for(thief, conn),
          str(je.dooms_for(thief, conn)))
    check("the old dooms stand beside them (bot, wite, the cell, pardon, "
          "acquit, the shire)",
          all(v in menu for v in ("doom_bot", "doom_wite", "doom_gaol",
                                  "pardon", "acquit", "send_to_shire")))
    nm = je.dooms_for(lord, conn)
    check("a NOBLE is never offered the stocks, the lash or the brand",
          not any(v in nm for v in ("doom_stocks", "doom_flog",
                                    "doom_brand")), str(nm))
    check("...but may be banished (any station)", "doom_banish" in nm)
    nc = je.dooms_for(com)
    check("without a conn the station is unknown: no body's doom offered",
          not any(v in nc for v in ("doom_stocks", "doom_flog",
                                    "doom_brand")), str(nc))
    asl = _case(conn, "pn_a_asl", "assault", "probe_pn_a_com", county)
    check("an assault may draw the stocks and the lash (not the brand)",
          {"doom_stocks", "doom_flog"} <= set(je.dooms_for(asl, conn))
          and "doom_brand" not in je.dooms_for(asl, conn))
    murder = _case(conn, "pn_a_mur", "murder", "probe_pn_a_com", county)
    mm = je.dooms_for(murder, conn)
    check("a slaying is never put to the post or banished: wergild, the "
          "cell, the rope",
          "doom_hang" in mm and "doom_banish" not in mm
          and "doom_stocks" not in mm, str(mm))
    emb = _case(conn, "pn_a_emb", "embezzlement", "probe_pn_a_com", county)
    check("a wrong the post does not answer (embezzlement) draws none",
          not any(v in je.dooms_for(emb, conn) for v in
                  ("doom_stocks", "doom_flog", "doom_brand")))
    # apply_doom is the law, the menu a courtesy
    for doom in ("stocks", "flog", "brand"):
        r = je.apply_doom(conn, lord, doom, by="lord", at_abs=1440 * 401)
        check(f"apply_doom refuses {doom} on a noble",
              r.get("ok") is False and je.case_of(conn, lord["id"])["state"]
              == "accused", str(r))
    if pid:
        pcase = _case(conn, "pn_a_pl", "theft", pid, county, court="shire")
        pm = je.dooms_for(pcase, conn)
        check("the player (always noble) is offered no body's doom and no "
              "banishment", not any(v in pm for v in
                                    ("doom_stocks", "doom_flog",
                                     "doom_brand", "doom_banish")), str(pm))
        r = je.apply_doom(conn, pcase, "banish", by="lord", at_abs=1440 * 401)
        check("apply_doom refuses to banish the player (C0's guard)",
              r.get("ok") is False and "banish" not in
              json.dumps(_doom_of(conn, pcase["id"])), str(r))
        for doom in ("stocks", "flog", "brand"):
            r = je.apply_doom(conn, pcase, doom, by="lord",
                              at_abs=1440 * 401)
            check(f"apply_doom refuses {doom} on the player",
                  r.get("ok") is False, str(r))


# ---------------------------------------------------------------------------
# B. the stocks
# ---------------------------------------------------------------------------

def section_b(conn, county, town):
    print("\nB. the stocks")
    check("STOCKS_MIN is a day on the green (600 game minutes)",
          jm.STOCKS_MIN == 600)
    for cid in ("probe_pn_b_thief", "probe_pn_b_eye", "probe_pn_b_far"):
        _soul(conn, cid)
    for i in range(3):
        _soul(conn, f"00_probe_pn_b_folk{i}", at=town)
    _soul(conn, "probe_pn_b_thief")
    # the thief starts somewhere other than the green
    other = next((t for c, t in _towns(conn) if c != county), None)
    if other:
        conn.execute("MATCH (c:Character {id: 'probe_pn_b_thief'}), "
                     "(l:LocationNode {id: $l}) CREATE (c)-[:LOCATED_IN]->(l)",
                     {"l": other})
    case = _case(conn, "pn_b", "theft", "probe_pn_b_thief", county,
                 victim="probe_pn_b_eye", accuser="probe_pn_b_eye")
    base = 1440 * 401 + 9 * 60
    r = je.apply_doom(conn, case, "stocks", by="lord", at_abs=base)
    check("the stocks are spoken", r.get("ok") and r.get("doom") == "stocks",
          str(r))
    check("the thief is SET on the county town's green",
          _where(conn, "probe_pn_b_thief") == town,
          f"{_where(conn, 'probe_pn_b_thief')} vs {town}")
    until = _one(conn, "MATCH (c:Character {id: 'probe_pn_b_thief'}) "
                       "RETURN c.stocks_until_min")
    check("...for STOCKS_MIN minutes from the sitting",
          until and int(until[0]) == base + jm.STOCKS_MIN, str(until))
    check("in_stocks reads the clock",
          pun.in_stocks(conn, "probe_pn_b_thief", base + 10)
          and not pun.in_stocks(conn, "probe_pn_b_thief",
                                base + jm.STOCKS_MIN))
    from db import order_engine
    rec = order_engine.active_order(conn, "probe_pn_b_thief", base + 10)
    check("a goto order holds them there (a kept placement)",
          bool(rec) and rec.get("origin") == "stocks"
          and rec.get("room") == town, str(rec))
    did = je._deed_id_of(conn, je.case_of(conn, case["id"]))
    knowers = {c: v for c, v, _p in deeds.knowers(conn, did)}
    check("the townsfolk who pass learn the deed via 'moot'",
          all(knowers.get(f"00_probe_pn_b_folk{i}") == "moot"
              for i in range(3)), str(knowers))
    check("the wronged and the accuser learn it too (the moot's people)",
          knowers.get("probe_pn_b_eye") in ("moot", "saw", "did"),
          str(knowers))
    check("a soul miles away does not", "probe_pn_b_far" not in knowers)
    c2 = je.case_of(conn, case["id"])
    check("the case is settled with the doom written on it",
          c2["state"] == "settled"
          and (c2["detail_obj"].get("doom") or {}).get("kind") == "stocks")
    dd = deeds.get(conn, did)
    check("the stocks have paid for it: the deed is absolved by 'doom'",
          dd and dd["punishment"] == "stocks" and dd["absolved"]
          and dd["absolved_by"] == "doom", str(dd))
    again = je.apply_doom(conn, c2, "stocks", by="lord", at_abs=base + 5)
    check("a doom already given is not given twice", again.get("ok") is False)
    freed = pun.release_stocks(conn, base + jm.STOCKS_MIN - 1)
    check("the stocks stay shut one minute short", not freed)
    freed = pun.release_stocks(conn, base + jm.STOCKS_MIN)
    check("...and open on the clock", freed == ["probe_pn_b_thief"], str(freed))
    check("the hold order is lifted with them",
          order_engine.active_order(conn, "probe_pn_b_thief",
                                    base + jm.STOCKS_MIN + 1) is None)
    check("the soul is not put back anywhere: they stand on the green still",
          _where(conn, "probe_pn_b_thief") == town)


# ---------------------------------------------------------------------------
# C. the lash
# ---------------------------------------------------------------------------

def section_c(conn, county):
    print("\nC. the lash")
    _soul(conn, "probe_pn_c_hurt", health=80)
    _soul(conn, "probe_pn_c_weak", health=30)
    _soul(conn, "probe_pn_c_dying", health=8)
    _soul(conn, "probe_pn_c_eye")
    base = 1440 * 402 + 9 * 60
    c1 = _case(conn, "pn_c1", "assault", "probe_pn_c_hurt", county,
               victim="probe_pn_c_eye", accuser="probe_pn_c_eye")
    r = je.apply_doom(conn, c1, "flog", by="lord", at_abs=base)
    h = _one(conn, "MATCH (c:Character {id: 'probe_pn_c_hurt'}) RETURN c.health")
    check("flogging takes 25 health", r.get("ok") and int(h[0]) == 55,
          f"{r} {h}")
    from db import temp_traits_engine as tte
    raw = _one(conn, "MATCH (c:Character {id: 'probe_pn_c_hurt'}) RETURN c.temp_traits")
    tt = json.loads(raw[0]) if raw and raw[0] else []
    wound = [t for t in tt if t.get("trait") == "Wounded"]
    cond = (wound[0].get("cond") or {}) if wound else {}
    check("...and leaves a Wounded condition (sev 2, flog)",
          len(wound) == 1 and wound[0].get("source") == "flog"
          and cond.get("sev") == 2, str(tt))
    check("...a wound a court gave cannot fester to death",
          not tte.may_fester(wound[0]) if wound else False)
    did = je._deed_id_of(conn, je.case_of(conn, c1["id"]))
    kn = {c: v for c, v, _p in deeds.knowers(conn, did)}
    check("the moot's people learn the deed via 'moot'",
          kn.get("probe_pn_c_eye") in ("moot", "saw"), str(kn))
    c2 = _case(conn, "pn_c2", "assault", "probe_pn_c_weak", county)
    je.apply_doom(conn, c2, "flog", by="lord", at_abs=base)
    h2 = _one(conn, "MATCH (c:Character {id: 'probe_pn_c_weak'}) "
                    "RETURN c.health")
    check("the lash never leaves a soul below 10", int(h2[0]) == 10, str(h2))
    c3 = _case(conn, "pn_c3", "assault", "probe_pn_c_dying", county)
    je.apply_doom(conn, c3, "flog", by="lord", at_abs=base)
    h3 = _one(conn, "MATCH (c:Character {id: 'probe_pn_c_dying'}) "
                    "RETURN c.health")
    check("...and never RAISES one already under it", int(h3[0]) == 8,
          str(h3))


# ---------------------------------------------------------------------------
# D. the brand
# ---------------------------------------------------------------------------

def section_d(conn, county):
    print("\nD. the brand")
    _soul(conn, "probe_pn_d_thief", traits=["Greedy", "Brave"], oft=1)
    _soul(conn, "probe_pn_d_eye")
    c = _case(conn, "pn_d", "theft", "probe_pn_d_thief", county,
              victim="probe_pn_d_eye", accuser="probe_pn_d_eye")
    r = je.apply_doom(conn, c, "brand", by="lord", at_abs=1440 * 403)
    row = _one(conn, "MATCH (x:Character {id: 'probe_pn_d_thief'}) "
                     "RETURN x.visible_traits")
    check("the brand is a permanent VISIBLE trait, appended to the rest",
          r.get("ok") and row[0] == ["Greedy", "Brave", jm.BRANDED_TRAIT],
          f"{r} {row}")
    check("...the dossier's visible traits carry it (the card's source)",
          jm.BRANDED_TRAIT in (row[0] or []))
    c2 = _case(conn, "pn_d2", "theft", "probe_pn_d_thief", county)
    pun.apply_effect(conn, c2, "brand", 404, 1440 * 404)
    pun.apply_effect(conn, c2, "brand", 404, 1440 * 404)
    row = _one(conn, "MATCH (x:Character {id: 'probe_pn_d_thief'}) "
                     "RETURN x.visible_traits")
    check("branding is idempotent: one mark however many times",
          list(row[0]).count(jm.BRANDED_TRAIT) == 1, str(row))
    did = je._deed_id_of(conn, je.case_of(conn, c["id"]))
    dd = deeds.get(conn, did)
    check("the brand does NOT absolve: the mark stays, and so does the wrong",
          dd and dd["punishment"] == "brand" and not dd["absolved"], str(dd))


# ---------------------------------------------------------------------------
# E. banishment
# ---------------------------------------------------------------------------

def section_e(conn, county, town, pid):
    print("\nE. banishment")
    structure = _one(conn, "MATCH (s:LocationNode {id: $t})-[:CONTAINS]->"
                           "(b:LocationNode) RETURN b.id ORDER BY b.id",
                     {"t": town})
    _soul(conn, "probe_pn_e_lord", noble=True, gold=100, at=town)
    _soul(conn, "probe_pn_e_com", gold=50, at=town)
    for cid in ("probe_pn_e_lord", "probe_pn_e_com"):
        if structure:
            conn.execute("MATCH (c:Character {id: $c}), (l:LocationNode "
                         "{id: $l}) CREATE (c)-[:SLEEPS_AT]->(l)",
                         {"c": cid, "l": structure[0]})
    for who, key in (("probe_pn_e_com", "pn_e1"),
                     ("probe_pn_e_lord", "pn_e2")):
        case = _case(conn, key, "theft", who, county,
                     court="hall" if who.endswith("com") else "shire")
        r = je.apply_doom(conn, case, "banish", by="lord", at_abs=1440 * 405)
        dest = _where(conn, who)
        check(f"{who.split('_')[-1]} is banished (any station)",
              r.get("ok") and r.get("doom") == "banish", str(r))
        check("...severed from the bed in the county",
              _one(conn, "MATCH (c:Character {id: $c})-[:SLEEPS_AT]->"
                         "(:LocationNode) RETURN 1", {"c": who}) is None)
        check("...and parked in ANOTHER county",
              dest and dest != town
              and _county_of_place(conn, dest) not in ("", county),
              f"{dest} in {_county_of_place(conn, dest)} vs {county}")
        check("...no wolf's head: no one may lawfully kill them",
              not je.is_outlawed(conn, who))
    g = _one(conn, "MATCH (c:Character {id: 'probe_pn_e_com'}) RETURN c.gold")
    check("banishment confiscates nothing (it is not outlawry)",
          int(g[0]) == 50, str(g))
    if pid:
        before = _where(conn, pid)
        pc = _case(conn, "pn_e_pl", "theft", pid, county, court="shire")
        r = je.apply_doom(conn, pc, "banish", by="lord", at_abs=1440 * 405)
        check("the player is never banished by a chip",
              r.get("ok") is False and _where(conn, pid) == before, str(r))


# ---------------------------------------------------------------------------
# F. the moot's keyed die
# ---------------------------------------------------------------------------

def _roll_case(conn, base, crime, who, county, want_under, tries=400):
    """A case whose |corporal roll falls under (True) / over (False) the
    corporal chance - the die is keyed, so we PICK the fixture."""
    for n in range(tries):
        key = f"{base}_{n}"
        r = je.h01(f"case_{key}|corporal")
        if (r < jm.CORPORAL_P) == want_under:
            return _case(conn, key, crime, who, county, minted=1440 * 400)
    return None


def section_f(conn, county):
    print("\nF. the moot's keyed die")
    _soul(conn, "probe_pn_f_pet", gold=300)
    _soul(conn, "probe_pn_f_blow", gold=300)
    _soul(conn, "probe_pn_f_lord", gold=300, noble=True)
    _soul(conn, "probe_pn_f_twice", gold=300, oft=1)
    _soul(conn, "probe_pn_f_red", gold=300)
    d_ord = _today_ord(conn) + 30
    # sev 3: stocks or the fine
    c = _roll_case(conn, "pn_f_pet", "theft", "probe_pn_f_pet", county, True)
    doom = je._doom_guilty(conn, c, county, d_ord, [], "moot")
    check("a petty thief whose roll falls under the chance is STOCKED",
          doom.get("kind") == "stocks", str(doom))
    check("...and loses no silver (the body answers in place of the fine)",
          je._gold_of(conn, "probe_pn_f_pet") == 300)
    c = _roll_case(conn, "pn_f_pet2", "theft", "probe_pn_f_pet", county, False)
    _soul(conn, "probe_pn_f_pet", gold=300)
    doom = je._doom_guilty(conn, c, county, d_ord, [], "moot")
    check("...over the chance he pays the old fine (bot, wite)",
          doom.get("kind") == "guilty", str(doom))
    # sev 4: the lash or the old path
    c = _roll_case(conn, "pn_f_blow", "assault", "probe_pn_f_blow", county,
                   True)
    doom = je._doom_guilty(conn, c, county, d_ord, [], "moot")
    check("a blow (severity 4) whose roll falls under the chance is "
          "FLOGGED", doom.get("kind") == "flog", str(doom))
    # a thief twice guilty: the brand, by the die
    c = _roll_case(conn, "pn_f_twice", "theft", "probe_pn_f_twice", county,
                   False)
    doom = je._doom_guilty(conn, c, county, d_ord, [], "moot")
    row = _one(conn, "MATCH (x:Character {id: 'probe_pn_f_twice'}) "
                     "RETURN x.visible_traits")
    check("a thief twice guilty is BRANDED (whatever the roll)",
          doom.get("kind") == "brand"
          and jm.BRANDED_TRAIT in (row[0] or []), f"{doom} {row}")
    # a noble: never
    c = _roll_case(conn, "pn_f_lord", "theft", "probe_pn_f_lord", county, True)
    c = _case(conn, "pn_f_lord", "theft", "probe_pn_f_lord", county,
              court="shire") if not c else c
    doom = je._doom_guilty(conn, c, county, d_ord, [], "moot")
    check("a noble draws the old doom, never the body's",
          doom.get("kind") == "guilty", str(doom))
    # the knob
    pun.CORPORAL_DICE = False
    try:
        _soul(conn, "probe_pn_f_pet", gold=300)
        c = _roll_case(conn, "pn_f_pet3", "theft", "probe_pn_f_pet", county,
                       True)
        doom = je._doom_guilty(conn, c, county, d_ord, [], "moot")
        check("with the dice off the old path is untouched",
              doom.get("kind") == "guilty", str(doom))
    finally:
        pun.CORPORAL_DICE = True


# ---------------------------------------------------------------------------
# G. the public hanging
# ---------------------------------------------------------------------------

def section_g(conn, county, town):
    print("\nG. the public hanging")
    from db import death_engine
    death_engine.ensure_schema(conn)
    for cid in ("probe_pn_g_red", "probe_pn_g_eye", "probe_pn_g_imm"):
        _soul(conn, cid, gold=10)
    for i in range(3):
        _soul(conn, f"00_probe_pn_g_folk{i}", at=town)
    _soul(conn, "probe_pn_g_red", gold=10)
    d_ord = _today_ord(conn) + 50
    at = d_ord * 1440 + 9 * 60 + 30            # the moot rises at half past 9
    case = _case(conn, "pn_g", "murder", "probe_pn_g_red", county,
                 victim="probe_pn_g_eye", accuser="probe_pn_g_eye")
    r = je.apply_doom(conn, case, "hang", by="lord", at_abs=at)
    dawn = (d_ord + 1) * 1440 + jm.EXECUTION_HOUR * 60
    check("the player's rope is DEFERRED: condemned, not hanged",
          r.get("ok") and r.get("kind") == "condemned"
          and int(r.get("dawn")) == dawn, str(r))
    alive = _one(conn, "MATCH (c:Character {id: 'probe_pn_g_red'}) "
                       "RETURN coalesce(c.is_dead, false)")
    check("the condemned is still alive, in the cell's keeping",
          alive and not alive[0])
    gd = _one(conn, "MATCH (c:Character {id: 'probe_pn_g_red'}) "
                    "RETURN c.gaoled_until_day")
    check("...held (gaoled_until_day) past the dawn",
          gd and int(gd[0]) > dawn // 1440, str(gd))
    ev = pun._exec_row(conn, pun.exec_event_id(case["id"]))
    check("the beat is minted for the next dawn on the green",
          ev and ev["state"] == "scheduled" and ev["abs_minute"] == dawn
          and ev["detail"].get("town") == town, str(ev))
    erow = _one(conn, "MATCH (e:EventNode {id: $id}) RETURN e.template_key, "
                      "e.type, e.room_id", {"id": pun.exec_event_id(case["id"])})
    check("...its template is death_execution, its room the town's green",
          erow and erow[0] == "death_execution" and erow[2] == town,
          str(erow))
    c1 = je.case_of(conn, case["id"])
    check("the case reads 'condemned, held for the rope' (the Moot Roll's "
          "own word)", c1["state"] == "settled"
          and (c1["detail_obj"].get("doom") or {}).get("kind") == "condemned"
          and pun.is_condemned(c1))
    check("run_due before the dawn does nothing",
          pun.fire_due_executions(conn, dawn - 1) == [])
    pun.run_due(conn, dawn)
    dead = _one(conn, "MATCH (c:Character {id: 'probe_pn_g_red'}) "
                      "RETURN coalesce(c.is_dead, false), c.death_cause, "
                      "c.died_minute")
    check("at the dawn the rope is done through the one kill gate "
          "(cause 'execution', at the dawn minute)",
          dead and dead[0] and dead[1] == "execution"
          and int(dead[2]) == dawn, str(dead))
    check("the beat is spent", pun._exec_row(
        conn, pun.exec_event_id(case["id"]))["state"] == "occurred")
    ddid = deeds.death_id("probe_pn_g_red")
    dd = deeds.get(conn, ddid)
    check("the death deed is recorded (a lawful killing)",
          dd and dd["kind"] == "lawful_kill", str(dd))
    kn = {c: v for c, v, _p in deeds.knowers(conn, ddid)}
    # Living Towns P6: the green learns it by being THERE (public_justice's witnesses: the
    # crowd the town sent), no longer every soul of the town
    from db import public_justice
    _sp = public_justice.get(conn, pun.exec_event_id(case["id"]))
    _wit = set((_sp or {}).get("detail", {}).get("witnesses") or [])
    _folk = {f"00_probe_pn_g_folk{i}" for i in range(3)}
    check("those on the green learn it via 'moot' - it is public; those not there do not",
          all(kn.get(f) == "moot" for f in _folk & _wit)
          and not any(f in kn for f in _folk - _wit)
          and not deeds.is_secret(conn, dd), f"{kn} witnesses={sorted(_wit)}")
    c2 = je.case_of(conn, case["id"])
    check("the case's doom now reads 'executed'",
          (c2["detail_obj"].get("doom") or {}).get("kind") == "executed")
    check("an old rope is not done twice", pun.fire_due_executions(
        conn, dawn + 5000) == [])
    # the arithmetic courts' rope stays immediate
    _soul(conn, "probe_pn_g_imm", gold=10)
    c3 = _case(conn, "pn_g_imm", "murder", "probe_pn_g_imm", county)
    je._execute(conn, c3, county, d_ord, [], "moot")
    dead = _one(conn, "MATCH (c:Character {id: 'probe_pn_g_imm'}) "
                      "RETURN coalesce(c.is_dead, false)")
    check("the arithmetic courts' rope (_execute) stays IMMEDIATE",
          dead and dead[0])
    # a GRAVE doom on the player outlaws him; a hang doom on the player now kills him
    pid = _one(conn, "MATCH (p:Character) WHERE 'Player' IN p.roles "
                     "RETURN p.id, p.roles ORDER BY p.id LIMIT 1")
    if pid:
        orig_pid, orig_roles = pid[0], list(pid[1] or ["Player"])
        _soul(conn, "probe_pn_g_pl", gold=10, noble=True)
        _soul(conn, "probe_pn_g_heir", gold=10, noble=True)
        conn.execute(
            "CREATE (t:TitleNode {id: 't_probe_pn_g', name: 'County of PnG', "
            "tier: 'Count', gold: 0, military_strength: 0, "
            "succession_law: 'Primogeniture', polygon: ''})")
        conn.execute(
            "MATCH (p:Character {id: 'probe_pn_g_pl'}), "
            "(h:Character {id: 'probe_pn_g_heir'}), "
            "(t:TitleNode {id: 't_probe_pn_g'}) "
            "SET p.roles = ['Player', 'Ruler', 'Count'], p.dynasty = 'House_PnG', "
            "h.dynasty = 'House_PnG' "
            "CREATE (p)-[:IS_PARENT_OF]->(h), (h)-[:IS_CHILD_OF]->(p), "
            "(p)-[:HOLDS_TITLE]->(t)")
        conn.execute("MATCH (c:Character {id: $id}) SET c.roles = $r",
                     {"id": orig_pid,
                      "r": [x for x in orig_roles if x != "Player"]})
        try:
            gc = _case(conn, "pn_g_pl_grave", "child_wrong",
                       "probe_pn_g_pl", county, court="shire")
            gd = je._doom_guilty(conn, gc, county, d_ord, [], court="shire")
            check("a GRAVE doom on an absent player outlaws him",
                  gd.get("kind") == "outlawed"
                  and je.is_outlawed(conn, "probe_pn_g_pl")
                  and not _one(conn, "MATCH (c:Character {id: 'probe_pn_g_pl'}) "
                                     "RETURN coalesce(c.is_dead, false)")[0],
                  str(gd))
            pc = _case(conn, "pn_g_pl", "murder", "probe_pn_g_pl", county,
                       court="shire")
            r = je.apply_doom(conn, pc, "hang", by="lord", at_abs=at)
            check("a hang doom on the player now kills him",
                  r.get("kind") == "executed"
                  and _one(conn, "MATCH (c:Character {id: 'probe_pn_g_pl'}) "
                                 "RETURN coalesce(c.is_dead, false)")[0],
                  str(r))
        finally:
            conn.execute("MATCH (t:TitleNode {id: 't_probe_pn_g'}) DETACH DELETE t")
            conn.execute(
                "MATCH (c:Character) "
                "WHERE c.id IN ['probe_pn_g_pl', 'probe_pn_g_heir'] "
                "SET c.roles = []")
            conn.execute("MATCH (c:Character {id: $id}) SET c.roles = $r",
                         {"id": orig_pid, "r": orig_roles})
            conn.execute("MATCH (g:GameState) SET g.succession = '', "
                         "g.game_over = false, g.game_over_payload = ''")


# ---------------------------------------------------------------------------
# H. the pardon
# ---------------------------------------------------------------------------

def section_h(conn, county, town, pid):
    print("\nH. the pardon")
    from db import drama_actions as da
    _soul(conn, "probe_pn_h_red", gold=10)
    _soul(conn, "probe_pn_h_eye")
    d_ord = _today_ord(conn) + 70
    at = d_ord * 1440 + 9 * 60 + 30
    case = _case(conn, "pn_h", "murder", "probe_pn_h_red", county,
                 victim="probe_pn_h_eye")
    je.apply_doom(conn, case, "hang", by="lord", at_abs=at)
    dawn = pun.pending_for(conn, "probe_pn_h_red")
    check("a rope waits for its dawn", bool(dawn) and dawn["case_id"]
          == case["id"], str(dawn))
    if not pid:
        check("the world has a player", False)
        return
    check("the chip's gate: the PLAYER who judged may pardon",
          pun.condemned_case_for_judge(conn, pid, "probe_pn_h_red")
          is not None)
    check("...no one else may", pun.condemned_case_for_judge(
        conn, "probe_pn_h_eye", "probe_pn_h_red") is None
        and pun.condemned_case_for_judge(conn, pid, "probe_pn_h_eye") is None)
    fort = _one(conn, "MATCH (f:LocationNode) WHERE f.type = 'Fortification' "
                      "RETURN f.id ORDER BY f.id")
    verbs = da.available_verbs(conn, pid, "probe_pn_h_red", fort[0])
    check("'pardon_condemned' is offered as a chip while the rope waits",
          any(v["verb"] == "pardon_condemned" for v in verbs), str(verbs))
    check("...with a label", "pardon_condemned" in da.VERB_LABELS
          and "pardon_condemned" in da.ARMED_VERBS)
    pl = {"id": pid, "name": "the lord"}
    npc = {"id": "probe_pn_h_red", "name": "probe_pn_h_red"}
    res = da.resolve_verb(conn, pl, npc, "pardon_condemned", case["id"],
                          fort[0])
    check("resolving it pardons: the beat is dropped",
          res.get("ok") and pun._exec_row(
              conn, pun.exec_event_id(case["id"]))["state"] == "pardoned",
          str(res))
    c = je.case_of(conn, case["id"])
    check("the case now reads pardon, the deed absolved",
          (c["detail_obj"].get("doom") or {}).get("kind") == "pardon"
          and c["state"] == "settled")
    gd = _one(conn, "MATCH (c:Character {id: 'probe_pn_h_red'}) "
                    "RETURN c.gaoled_until_day, coalesce(c.is_dead, false)")
    check("the cell is opened and the soul lives",
          int(gd[0]) == 0 and not gd[1], str(gd))
    # THE PUBLIC RECORD (WP-WORD 11-29): the pardon is a judgement of its own, the lord its actor
    jd = [r for r in deeds._rows(
        conn, "MATCH (d:Deed) WHERE d.kind = 'judgement' AND d.ref_id = $c "
              "RETURN d.id, d.facts ORDER BY d.id", {"c": case["id"]})]
    check("the pardon mints its judgement deed (mercy, doom:pardon)",
          len(jd) == 1 and "doom:pardon" in (jd[0][1] or "")
          and "mercy" in (jd[0][1] or ""), str(jd))
    if jd:
        _inv = [(c, r) for c, r in deeds.involved(conn, jd[0][0])]
        check("...the lord its actor, the pardoned its victim",
              (pid, "actor") in _inv and ("probe_pn_h_red", "victim") in _inv, str(_inv))
    import deeds_api
    rec = deeds_api.public_record(conn, pid, "probe_pn_h_red")
    check("the dossier's record reads the pardon",
          any(r["line"].startswith("Pardoned of") for r in rec), str(rec))
    res2 = da.resolve_verb(conn, pl, npc, "pardon_condemned", case["id"], fort[0])
    jd2 = deeds._rows(conn, "MATCH (d:Deed) WHERE d.kind = 'judgement' AND "
                            "d.ref_id = $c RETURN d.id", {"c": case["id"]})
    check("pardoning twice changes nothing (refused; still one record)",
          not res2.get("ok") and len(jd2) == 1, f"{res2} {jd2}")
    # the lord's OWN record: a shire's doom over him reads as the shire's, never "your moot"
    from db import town_court as _tc_h
    _sdid = _tc_h.record_judgement(conn, {"id": "probe_pn_h_self", "accused_id": pid, "crime": "theft"},
                                   "guilty", "probe_pn_h_eye", at, ["court:shire"], teach_doers=False)
    check("...a doom only a party to is off his record until word of it comes (W7c)",
          not deeds_api.public_record(conn, pid, pid) or not _sdid)
    deeds.learn(conn, pid, _sdid, "told", at, queue=False)       # as _court_word's delivery teaches it
    own = deeds_api.public_record(conn, pid, pid)
    check("his own record shows the shire's doom over him",
          any("at the shire" in r["line"] and r["line"].startswith("Doomed for") for r in own),
          str(own))
    pun.run_due(conn, (d_ord + 5) * 1440)
    alive = _one(conn, "MATCH (c:Character {id: 'probe_pn_h_red'}) "
                       "RETURN coalesce(c.is_dead, false)")
    check("the dawn passes and nothing hangs", alive and not alive[0])
    check("the chip is gone with the beat", not any(
        v["verb"] == "pardon_condemned" for v in
        da.available_verbs(conn, pid, "probe_pn_h_red", fort[0])))
    # after the beat fires there is no pardon
    _soul(conn, "probe_pn_h_late", gold=10)
    c2 = _case(conn, "pn_h2", "murder", "probe_pn_h_late", county)
    je.apply_doom(conn, c2, "hang", by="lord", at_abs=at)
    pun.run_due(conn, (d_ord + 2) * 1440)
    r = je.apply_doom(conn, je.case_of(conn, c2["id"]), "pardon", by="lord",
                      at_abs=(d_ord + 2) * 1440)
    check("once the beat has fired the pardon is refused",
          r.get("ok") is False, str(r))


# ---------------------------------------------------------------------------
# I. N daily passes == one N-day jump
# ---------------------------------------------------------------------------

def section_i(conn, county):
    print("\nI. N daily passes == one N-day jump")
    d_ord = _today_ord(conn) + 90
    at = d_ord * 1440 + 9 * 60 + 30
    for cid in ("probe_pn_i_a", "probe_pn_i_b"):
        _soul(conn, cid, gold=10)
    ca = _case(conn, "pn_i_a", "murder", "probe_pn_i_a", county)
    cb = _case(conn, "pn_i_b", "murder", "probe_pn_i_b", county)
    je.apply_doom(conn, ca, "hang", by="lord", at_abs=at)
    je.apply_doom(conn, cb, "hang", by="lord", at_abs=at)
    dawn = (d_ord + 1) * 1440 + jm.EXECUTION_HOUR * 60
    # stepped: one pass a day
    for d in range(d_ord, d_ord + 5):
        pun.day_pass(conn, d)
        if d <= d_ord + 1:
            row = _one(conn, "MATCH (c:Character {id: 'probe_pn_i_a'}) "
                             "RETURN coalesce(c.is_dead, false)")
            check(f"day {d - d_ord}: the dawn is not behind the day's "
                  f"start yet - nobody hangs", not row[0])
    ra = _one(conn, "MATCH (c:Character {id: 'probe_pn_i_a'}) RETURN "
                    "coalesce(c.is_dead, false), c.died_minute")
    # jumped: one pass at the far day (a pass is a function of (world, d))
    pun.day_pass(conn, d_ord + 4)
    rb = _one(conn, "MATCH (c:Character {id: 'probe_pn_i_b'}) RETURN "
                    "coalesce(c.is_dead, false), c.died_minute")
    check("both hang, at the SAME dawn minute, stepped or jumped",
          ra[0] and rb[0] and int(ra[1]) == int(rb[1]) == dawn,
          f"{ra} {rb} {dawn}")


# ---------------------------------------------------------------------------
# J. infamy, a read
# ---------------------------------------------------------------------------

def section_j(conn, county):
    print("\nJ. infamy (a read)")
    for cid in ("probe_pn_j_doer", "probe_pn_j_knows", "probe_pn_j_blind"):
        _soul(conn, cid)
    check("nothing is known: no infamy, no word",
          deeds.infamy(conn, "probe_pn_j_knows", "probe_pn_j_doer") == 0
          and deeds.infamy_word(0) == "")
    d1 = deeds.record(conn, "theft", "probe_pn_j_doer", county_id=county,
                      minute=1440 * 410, deed_id="deed_pn_j_theft")
    deeds.learn(conn, "probe_pn_j_knows", d1, "saw", 1440 * 410, feel=False,
                queue=False)
    i1 = deeds.infamy(conn, "probe_pn_j_knows", "probe_pn_j_doer")
    check("a known theft (severity 3) is talked of",
          i1 == 3 and deeds.infamy_word(i1) == "talked of", str(i1))
    check("what a soul has not heard is not their view of the doer",
          deeds.infamy(conn, "probe_pn_j_blind", "probe_pn_j_doer") == 0)
    check("a soul's view of itself is nil",
          deeds.infamy(conn, "probe_pn_j_doer", "probe_pn_j_doer") == 0)
    d2 = deeds.record(conn, "assault", "probe_pn_j_doer", county_id=county,
                      minute=1440 * 411, deed_id="deed_pn_j_assault")
    deeds.learn(conn, "probe_pn_j_knows", d2, "told", 1440 * 411, feel=False,
                queue=False)
    i2 = deeds.infamy(conn, "probe_pn_j_knows", "probe_pn_j_doer")
    check("infamy RISES with the deeds known (3 + 4 = 7: of ill repute)",
          i2 == 7 and deeds.infamy_word(i2) == "of ill repute", str(i2))
    d3 = deeds.record(conn, "murder", "probe_pn_j_doer", county_id=county,
                      minute=1440 * 412, deed_id="deed_pn_j_murder")
    deeds.learn(conn, "probe_pn_j_knows", d3, "told", 1440 * 412, feel=False,
                queue=False)
    i3 = deeds.infamy(conn, "probe_pn_j_knows", "probe_pn_j_doer")
    check("...and a murder makes the doer notorious (16)",
          i3 == 16 and deeds.infamy_word(i3) == "notorious", str(i3))
    deeds.set_outcome(conn, d3, "pardon", absolved=True, absolved_by="pardon")
    i4 = deeds.infamy(conn, "probe_pn_j_knows", "probe_pn_j_doer")
    check("infamy FALLS when a deed is absolved", i4 == 7, str(i4))
    deeds.set_outcome(conn, d1, "stocks", absolved=True, absolved_by="doom")
    deeds.set_outcome(conn, d2, "stocks", absolved=True, absolved_by="doom")
    check("...to nothing when all are",
          deeds.infamy_word_of(conn, "probe_pn_j_knows",
                               "probe_pn_j_doer") == "")
    check("the thresholds are the deeds module's own",
          (deeds.INFAMY_TALKED, deeds.INFAMY_ILL_REPUTE,
           deeds.INFAMY_NOTORIOUS) == (1, 4, 9))
    src = open(os.path.join(os.path.dirname(HERE), "player_api.py"),
               encoding="utf-8").read()
    check("the dossier payload carries the word (player_api, absent when "
          "empty)", 'page["infamy_word"]' in src
          and "infamy_word_of" in src)
    check("INFAMY IS NOT A COLUMN: nothing stores it",
          not any("infamy" in (r[1] or "") for r in
                  _rows(conn, "CALL TABLE_INFO('Character') RETURN *")))


# ---------------------------------------------------------------------------

# ---------------------------------------------------------------------------
# K. the lord's own hall (the parley chips)
# ---------------------------------------------------------------------------

def _player_soke(conn):
    prow = _one(conn, "MATCH (p:Character) WHERE 'Player' IN p.roles "
                      "RETURN p.id ORDER BY p.id")
    if not prow:
        return None, None
    for cap, fort in _rows(
            conn,
            "MATCH (p:Character {id: $p})-[:HOLDS_TITLE]->(t:TitleNode)"
            "-[:CAPITAL_LOCATION]->(cap:LocationNode) "
            "OPTIONAL MATCH (cap)-[:CONTAINS]->"
            "(f:LocationNode {type: 'Fortification'}) "
            "RETURN cap.id, f.id", {"p": prow[0]}):
        fid = fort or cap
        # a ducal title's capital is no county seat: take a seat the moot sits at
        from db import moot_session as _ms
        if fid and je.player_holds_soke(conn, fid) \
                and _ms.seat_of(conn, fid):
            return prow[0], fid
    return prow[0], None


def section_k(conn):
    print("\nK. the lord's own hall (the chips and their forms)")
    # The hall chip needs a docket case the lord has been told of; the
    # told-before-tried rule is told_gate_probe's, so strip the daily word's
    # `told_seeded` stamp (a world it ran in carries it) and see one docket.
    from db import matters as mt
    mt.save_matters_state(conn, {k: v for k, v in
                                 mt.load_matters_state(conn).items()
                                 if k not in ("told_seeded", "daily_word_day",
                                              "daily_word_mail_min")})
    je._told_armed.clear()
    from db import drama_actions as da
    pid, fort = _player_soke(conn)
    if not (pid and fort):
        check("the player holds a soke", False, "K skipped")
        return
    county = je.county_of(conn, fort)
    for v in ("doom_stocks", "doom_flog", "doom_brand", "doom_banish"):
        check(f"{v} is a labelled, armed doom verb",
              v in da.VERB_LABELS and v in da.ARMED_VERBS
              and da._DOOM_VERBS[v] == v.split("_")[1])
    _soul(conn, "probe_pn_k_thief", gold=20, oft=1)
    _soul(conn, "probe_pn_k_lord", noble=True)
    case = _case(conn, "pn_k", "theft", "probe_pn_k_thief", county)
    je._set_case(conn, case["id"], fort_id=fort)
    verbs = da.available_verbs(conn, pid, "probe_pn_k_thief", fort)
    check("the hall's chips carry the new dooms (the cap of four chips "
          "shows the first four in the menu's order)",
          all(v["verb"] in da.VERB_LABELS for v in verbs) and verbs,
          str([v["verb"] for v in verbs]))
    npc = {"id": "probe_pn_k_thief", "name": "Wat"}
    pl = {"id": pid, "name": "the lord"}
    res = da.resolve_verb(conn, pl, npc, "doom_brand", case["id"], fort)
    check("the brand spoken in the hall lands and the soul performs it",
          res.get("ok") and res.get("applied") == "doom_brand"
          and res.get("directive") and not res.get("canned_speech"),
          str(res))
    row = _one(conn, "MATCH (x:Character {id: 'probe_pn_k_thief'}) "
                     "RETURN x.visible_traits")
    check("...the mark is on him", jm.BRANDED_TRAIT in (row[0] or []))
    _soul(conn, "probe_pn_k_twice", gold=20)
    c2 = _case(conn, "pn_k2", "assault", "probe_pn_k_twice", county)
    je._set_case(conn, c2["id"], fort_id=fort)
    for verb, key in (("doom_stocks", "stocks"), ("doom_flog", "flog")):
        _soul(conn, "probe_pn_k_twice", gold=20)
        c2 = _case(conn, f"pn_k2_{key}", "assault", "probe_pn_k_twice",
                   county)
        je._set_case(conn, c2["id"], fort_id=fort)
        r = da.resolve_verb(conn, pl, {"id": "probe_pn_k_twice",
                                       "name": "Alf"}, verb, c2["id"], fort)
        check(f"{verb} spoken in the hall lands",
              r.get("ok") and r.get("applied") == f"doom_{key}"
              and r.get("directive"), str(r))
    c3 = _case(conn, "pn_k3", "theft", "probe_pn_k_lord", county,
               court="hall")
    je._set_case(conn, c3["id"], fort_id=fort)
    r = da.resolve_verb(conn, pl, {"id": "probe_pn_k_lord", "name": "Sir"},
                        "doom_stocks", c3["id"], fort)
    check("the stocks on a noble in the hall: refused as 'no longer "
          "before the court' (the menu never offered it)",
          r.get("ok") is False
          and je.case_of(conn, c3["id"])["state"] == "accused", str(r))


# ---------------------------------------------------------------------------
# L. staged punishment pardons & county-lord prerogative (OI-1070)
# ---------------------------------------------------------------------------

def section_l(conn, pid):
    print("\nL. staged punishment pardons & county-lord prerogative (OI-1070)")
    if not pid:
        check("L world has a player", False)
        return
    from db import drama_actions as da, public_justice as pj, shire_session, order_engine
    held = pun.held_counties(conn, pid)
    check("L player directly holds at least one county", bool(held), str(held))
    if not held:
        return
    my_cty = held[0]
    my_town = pun._town_of(conn, my_cty)[0]
    other_cty = next((c for c, _t in _towns(conn) if c not in held), None)
    fort = _one(conn, "MATCH (f:LocationNode) WHERE f.type = 'Fortification' "
                      "RETURN f.id ORDER BY f.id LIMIT 1")[0]
    house_row = _one(conn, "MATCH (s:LocationNode {id: $t})-[:CONTAINS]->(b:LocationNode) "
                           "WHERE b.type = 'Structure' RETURN b.id ORDER BY b.id LIMIT 1",
                     {"t": my_town})
    my_house = house_row[0] if house_row else my_town
    pl = {"id": pid, "name": "the lord"}

    # 1. Scheduled stocks pardoned before noon (own judgement)
    _soul(conn, "probe_pn_l_st", at=my_house)
    d_ord = _today_ord(conn) + 120
    at = d_ord * 1440 + 9 * 60 + 30
    c_st = _case(conn, "pn_l_st", "theft", "probe_pn_l_st", my_cty)
    je.apply_doom(conn, c_st, "stocks", by="lord", at_abs=at)
    c_st = je.case_of(conn, c_st["id"])
    ev_st = pun.staged_event_id(c_st["id"])
    check("L1 scheduled stocks is pardonable and stores staged ev_id in detail.doom",
          pun.is_pardonable_staged(conn, c_st, now_min=at + 5)
          and (c_st["detail_obj"].get("doom") or {}).get("staged") == ev_st)
    verbs_st = da.available_verbs(conn, pid, "probe_pn_l_st", fort)
    pchip_st = next((v for v in verbs_st if v["verb"] == "pardon_condemned"), None)
    check("L1 stocks pardon chip carries exact label",
          bool(pchip_st) and pchip_st["label"] == "Pardon — release from the stocks", str(pchip_st))
    r_st = da.resolve_verb(conn, pl, {"id": "probe_pn_l_st", "name": "St"},
                           "pardon_condemned", c_st["id"], fort)
    check("L1 pardoning scheduled stocks marks EventNode 'pardoned', rewrites case & mints judgement deed",
          r_st.get("ok") and pun._exec_row(conn, ev_st)["state"] == "pardoned"
          and (je.case_of(conn, c_st["id"])["detail_obj"].get("doom") or {}).get("kind") == "pardon"
          and bool(deeds._rows(conn, "MATCH (d:Deed) WHERE d.kind = 'judgement' AND d.ref_id = $c "
                                     "RETURN d.id", {"c": c_st["id"]})), str(r_st))

    # 2. Active pillory pardoned mid-term (false_measure): clears stocks_until_min, order & restores home
    _soul(conn, "probe_pn_l_pil", at=my_house)
    c_pil = _case(conn, "pn_l_pil", "false_measure", "probe_pn_l_pil", my_cty)
    je.apply_doom(conn, c_pil, "stocks", by="lord", at_abs=at)
    ev_pil = pun.staged_event_id(c_pil["id"])
    noon_pil = pj.get(conn, ev_pil)["start"]
    pj.fire_due(conn, noon_pil, blocked=set(), locations={})
    c_pil = je.case_of(conn, c_pil["id"])
    check("L2 active pillory mid-term is pardonable with pillory chip label",
          pun.is_pardonable_staged(conn, c_pil, now_min=noon_pil + 20)
          and any(v["verb"] == "pardon_condemned"
                  and v["label"] == "Pardon — release from the pillory"
                  for v in da.available_verbs(conn, pid, "probe_pn_l_pil", fort)))
    r_pil = je.apply_doom(conn, c_pil, "pardon", by="lord", at_abs=noon_pil + 20)
    check("L2 pardoning active pillory frees soul, clears order, and restores durable home anchor",
          r_pil.get("ok") and pun._exec_row(conn, ev_pil)["state"] == "pardoned"
          and not pun.in_stocks(conn, "probe_pn_l_pil", noon_pil + 21)
          and order_engine.active_order(conn, "probe_pn_l_pil", noon_pil + 21) is None
          and _where(conn, "probe_pn_l_pil") == my_house,
          f"{r_pil} where={_where(conn, 'probe_pn_l_pil')} want={my_house}")
    check("L2 second pardon is refused",
          je.apply_doom(conn, je.case_of(conn, c_pil["id"]), "pardon", by="lord",
                        at_abs=noon_pil + 25).get("ok") is False)

    # 3. Scheduled flogging pardoned before noon vs refused after noon
    _soul(conn, "probe_pn_l_fl", health=90, at=my_house)
    c_fl = _case(conn, "pn_l_fl", "assault", "probe_pn_l_fl", my_cty)
    je.apply_doom(conn, c_fl, "flog", by="lord", at_abs=at)
    ev_fl = pun.staged_event_id(c_fl["id"])
    noon_fl = pj.get(conn, ev_fl)["start"]
    check("L3 scheduled flogging offers 'Pardon — remit the lash'",
          any(v["verb"] == "pardon_condemned" and v["label"] == "Pardon — remit the lash"
              for v in da.available_verbs(conn, pid, "probe_pn_l_fl", fort)))
    r_fl = je.apply_doom(conn, je.case_of(conn, c_fl["id"]), "pardon", by="lord", at_abs=at + 10)
    pj.fire_due(conn, noon_fl + 10, blocked=set(), locations={})
    h_fl = _one(conn, "MATCH (c:Character {id: 'probe_pn_l_fl'}) RETURN c.health")[0]
    check("L3 pardoned flogging never strikes at noon (health stays 90)",
          r_fl.get("ok") and pun._exec_row(conn, ev_fl)["state"] == "pardoned" and int(h_fl) == 90,
          f"{r_fl} h={h_fl}")
    _soul(conn, "probe_pn_l_fl2", health=90, at=my_house)
    c_fl2 = _case(conn, "pn_l_fl2", "assault", "probe_pn_l_fl2", my_cty)
    je.apply_doom(conn, c_fl2, "flog", by="lord", at_abs=at)
    noon_fl2 = pj.get(conn, pun.staged_event_id(c_fl2["id"]))["start"]
    pj.fire_due(conn, noon_fl2, blocked=set(), locations={})
    check("L3 flogging already struck cannot be pardoned",
          not pun.is_pardonable_staged(conn, je.case_of(conn, c_fl2["id"]), now_min=noon_fl2 + 5)
          and je.apply_doom(conn, je.case_of(conn, c_fl2["id"]), "pardon", by="lord",
                            at_abs=noon_fl2 + 5).get("ok") is False)

    # 4. County-lord prerogative vs unheld county vs own judgement in unheld county
    sheriff_my = shire_session.sheriff_of(conn, my_cty, create=True)
    _soul(conn, "probe_pn_l_sh", at=my_house)
    c_sh = _case(conn, "pn_l_sh", "murder", "probe_pn_l_sh", my_cty, court="shire", state="bound_over")
    je.apply_doom(conn, c_sh, "hang", by="shire", at_abs=at)
    check("L4 county-lord prerogative: player may pardon sheriff's hanging in directly held county",
          sheriff_my != pid and pun.condemned_case_for_judge(conn, pid, "probe_pn_l_sh") is not None
          and any(v["verb"] == "pardon_condemned" and v["label"] == "Pardon the condemned"
                  for v in da.available_verbs(conn, pid, "probe_pn_l_sh", fort)))
    r_sh = da.resolve_verb(conn, pl, {"id": "probe_pn_l_sh", "name": "Sh"},
                           "pardon_condemned", c_sh["id"], fort)
    jd_sh = [r[0] for r in deeds._rows(
        conn, "MATCH (d:Deed) WHERE d.kind = 'judgement' AND d.ref_id = $c "
              "RETURN d.id, d.facts ORDER BY d.id", {"c": c_sh["id"]})
        if "doom:pardon" in (r[1] or "")]
    inv_sh = list(deeds.involved(conn, jd_sh[0])) if jd_sh else []
    check("L4 county-lord pardon drops sheriff's rope and credits player as actor on pardon deed",
          r_sh.get("ok") and (pid, "actor") in inv_sh
          and pun._exec_row(conn, pun.exec_event_id(c_sh["id"]))["state"] == "pardoned",
          f"{r_sh} inv={inv_sh}")
    if other_cty:
        _soul(conn, "probe_pn_l_fo", at=pun._town_of(conn, other_cty)[0])
        c_fo = _case(conn, "pn_l_fo", "murder", "probe_pn_l_fo", other_cty,
                     court="shire", state="bound_over")
        je.apply_doom(conn, c_fo, "hang", by="shire", at_abs=at)
        check("L4 player CANNOT pardon sheriff's hanging in an UNHELD county",
              pun.condemned_case_for_judge(conn, pid, "probe_pn_l_fo") is None
              and not any(v["verb"] == "pardon_condemned"
                          for v in da.available_verbs(conn, pid, "probe_pn_l_fo", fort)))
        _soul(conn, "probe_pn_l_own", at=pun._town_of(conn, other_cty)[0])
        c_own = _case(conn, "pn_l_own", "theft", "probe_pn_l_own", other_cty)
        c_own["detail_obj"]["judged_by"] = pid
        je._save_case_detail(conn, c_own)
        je.apply_doom(conn, je.case_of(conn, c_own["id"]), "stocks", by="lord", at_abs=at)
        check("L4 player CAN pardon his OWN staged stocks even in an unheld county",
              pun.condemned_case_for_judge(conn, pid, "probe_pn_l_own", now_min=at + 5) is not None)


def main():
    print("=== punishments probe (Crimes & Punishment C9) ===")
    db_dir = world_paths.db_file()
    print(f"world: {db_dir}")
    db = kuzu.Database(db_dir)
    conn = kuzu.Connection(db)
    try:
        je.configure(conn)
        try:
            deeds.configure(conn)
        except Exception as exc:
            print(f"  [setup] deeds schema: {exc}")
        pun.ensure_schema(conn)
        towns = _towns(conn)
        check("the world has counties with a town", len(towns) >= 2,
              str(len(towns)))
        if len(towns) < 2:
            return
        # a county whose lord is not the player: keep the audience plain
        county, town = towns[0]
        pid = _one(conn, "MATCH (p:Character) WHERE 'Player' IN p.roles "
                         "RETURN p.id ORDER BY p.id")
        pid = pid[0] if pid else None
        section_a(conn, county, pid)
        # B and C pin the BODY's effects (the green, the term, the lash); since Living Towns P6
        # a county with a town stages them for its market-day noon (public_justice_probe pins
        # that), so here they are done at once, as the knob's own off-switch does
        from db import public_justice
        public_justice.PUBLIC = False
        try:
            section_b(conn, county, town)
            section_c(conn, county)
        finally:
            public_justice.PUBLIC = True
        section_d(conn, county)
        section_e(conn, county, town, pid)
        section_f(conn, county)
        section_g(conn, county, town)
        section_h(conn, county, town, pid)
        section_i(conn, county)
        section_j(conn, county)
        section_k(conn)
        section_l(conn, pid)
    finally:
        pun.CORPORAL_DICE = True
        del conn
        db.close()

    print(f"\n=== {PASS} passed, {FAIL} failed ===")
    sys.exit(0 if FAIL == 0 else 1)


if __name__ == "__main__":
    main()
