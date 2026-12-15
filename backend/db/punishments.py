"""
punishments.py - PUNISHMENTS THAT MARK (Crimes & Punishment C9).

The justice ledger (justice_engine) dooms in silver, the cell and the rope.
This module is the BODY'S half of the law, and the public hanging:

  STOCKS   a commoner is set on the green for jm.STOCKS_MIN game minutes; the
           townsfolk who pass learn the deed via 'moot'.
  FLOG     health -jm.FLOG_HEALTH (never below jm.FLOG_HEALTH_FLOOR) and a
           Wounded temp trait for jm.WOUNDED_MIN; all at the moot learn.
  BRAND    the permanent VISIBLE trait jm.BRANDED_TRAIT, appended once; all
           at the moot learn. Spoken on a thief twice guilty.
  BANISH   the soul is severed from home and bed in the county (the outlawry
           severing WITHOUT the wolf's head: no one may lawfully kill them) and
           parked in the nearest other county's town. Never the player.

THE STATION RULE. A noble is never put in the stocks, flogged or branded:
fines, the cell, banishment (and the shire's beheading, C7) are theirs. The
player is always noble (justice_engine._is_noble). Every effect here
re-checks it, whoever asked: the menu (dooms_for) is a courtesy, never the law.

THE DIE. For a commoner the moot's keyed die (justice_engine._doom_guilty)
asks corporal_pick: a petty wrong (severity <= 3) is stocks or the fine, a
graver (4-5) the lash or the old path, a thief twice guilty the brand; the
rope (severity >= 8) is as it was. The roll is h01(case|corporal): the SAME
answer on every replay.

THE PUBLIC HANGING. A rope spoken by the player's chip no longer kills at
once: the condemned waits in the cell (gaoled_until_day), an EventNode of type
'public_execution' (template death_execution) is minted for the NEXT DAWN on
the town's green, and when it fires the death goes through
death_engine.kill(cause 'execution') and the audience learns the deed via
'moot'. Until it fires the judge may PARDON (apply_doom 'pardon' on the
condemned case drops the beat). The arithmetic courts' rope (NPC moots, the
shire) stays immediate: nobody watches them.

WHY THE EVENT IS NOT A 'drama_beat'. drama_engine's beat machinery is the
castle's: it pins witnesses from the roster and stages the subject in the
beat's room. A green is no castle room, so the carrier has its own type and
this module fires it - from the daily pass (replay-equivalent: every beat due
by the day's start) and from drama_engine.on_tick (the minute it is due).

KEPT PLACEMENTS (the walk-only law's exceptions, by design): the stocks put
the soul on the green by a LOCATED_IN edge and hold them there with a goto
order; the cell holds the condemned by the gaol staging.
"""
import datetime
import json

from db import justice_engine as je
from db import justice_model as jm

_rows = je._rows
_one = je._one
h01 = je.h01

EXEC_TYPE = "public_execution"
EXEC_TEMPLATE = "death_execution"
AUDIENCE_CAP = 12             # the moot's own people who learn a lash / brand
CORPORAL_DICE = True          # False: the keyed die never picks a corporal doom

_schema = {"done": False}


def ensure_schema(conn):
    """The one column (a plain INT64, DEFAULT 0 - Kuzu law 10 is about
    STRING). Also in justice_engine._ALTERS for the boot."""
    if conn.__dict__.get("_sov_ddl_punishments"):
        return
    try:
        conn.execute("ALTER TABLE Character ADD stocks_until_min INT64 "
                     "DEFAULT 0")
    except Exception:
        pass  # already there
    _schema["done"] = True
    conn.__dict__["_sov_ddl_punishments"] = True


# ---------------------------------------------------------------------------
# small readers
# ---------------------------------------------------------------------------

def _player_id(conn):
    row = _one(conn, "MATCH (c:Character) WHERE 'Player' IN c.roles "
                     "RETURN c.id ORDER BY c.id")
    return row[0] if row else None


def _alive(conn, cid):
    row = _one(conn, "MATCH (c:Character {id: $id}) "
                     "RETURN coalesce(c.is_dead, false)", {"id": cid})
    return bool(row) and not bool(row[0])


def _prior_guilty(conn, cid):
    row = _one(conn, "MATCH (c:Character {id: $id}) "
                     "RETURN coalesce(c.oft_guilty, 0)", {"id": cid})
    return int(row[0]) if row else 0


def _county_for(conn, case, accused):
    """The county the matter belongs to: the case's, else the one its fort
    stands in, else where the accused calls home."""
    county = case.get("county_id") or ""
    if county:
        return county
    if case.get("fort_id"):
        county = je.county_of(conn, case["fort_id"])
    if not county:
        try:
            from db import post_engine
            home = post_engine.place_of_char(conn, accused)
            county = je.county_of(conn, home) if home else ""
        except Exception:
            county = ""
    return county or ""


def _town_of(conn, county_id):
    """(settlement id, name) of the county's town - the green. poi_generator
    founds exactly one per county; the first by id if ever more."""
    if not county_id:
        return None
    row = _one(conn, "MATCH (co:LocationNode {id: $c})-[:CONTAINS]->"
                     "(s:LocationNode) WHERE s.type = 'Settlement' "
                     "RETURN s.id, s.name ORDER BY s.id", {"c": county_id})
    return (row[0], row[1] or "the green") if row else None


def _tok(cid):
    return je._tok(cid)


def held_counties(conn, cid):
    """County LocationNode ids directly held by `cid` via Count-tier titles, sorted."""
    if not cid:
        return []
    out = set()
    for lid, ltype in _rows(
            conn,
            "MATCH (c:Character {id: $c})-[:HOLDS_TITLE]->(t:TitleNode {tier: 'Count'})"
            "-[:CAPITAL_LOCATION]->(l:LocationNode) "
            "RETURN DISTINCT l.id, l.type ORDER BY l.id", {"c": cid}):
        if ltype == "County":
            out.add(lid)
        elif lid:
            cty = je.county_of(conn, lid)
            if cty:
                out.add(cty)
    return sorted(out)


def may_pardon(conn, actor_id, judge_id="", county_id="", case=None):
    """True when `actor_id` may pardon a staged punishment: either they personally
    spoke the judgement (`judge_id == actor_id`) anywhere, OR they directly hold
    the county (county-lord prerogative, OI-1070)."""
    if not actor_id:
        return False
    if judge_id and judge_id == actor_id:
        return True
    cty = county_id or ((case or {}).get("county_id") or "")
    if not cty and case:
        cty = _county_for(conn, case, case.get("accused_id") or "")
    return bool(cty and cty in held_counties(conn, actor_id))


def _is_stocks_crime(crime):
    from db import public_justice as pj
    return crime in jm.STOCKS_CRIMES or crime in pj.PILLORY_CRIMES


# ---------------------------------------------------------------------------
# the station rule and the menu
# ---------------------------------------------------------------------------

def station_refusal(conn, case, doom):
    """'' when the court may speak this doom over this soul, else the reason.
    The station rule (nobles are never stocked, flogged or branded) and the
    player guard (no court he did not attend banishes the lord)."""
    accused = case.get("accused_id") or ""
    if doom in ("stocks", "flog", "brand"):
        if je._is_noble(conn, accused):
            return "a noble is fined, gaoled or banished - never put to the body"
        spec = jm.classify(case.get("crime"))
        if spec["class"] not in jm.CORPORAL_CLASSES \
                or int(spec["severity"]) > jm.CORPORAL_MAX_SEVERITY:
            return "that wrong is not answered at the post"
    if doom == "banish":
        if je._is_player_cid(conn, accused):
            return "no court he did not attend may banish the lord"
        if case.get("crime") == "murder":
            return "a slaying is answered in blood-price or the rope"
    return ""


def menu_for(conn, case):
    """The punishments that mark a judge may be offered for this case, as the
    chip verbs, in menu order: ([stocks, flog, brand], [banish]). Without a
    conn the station is unknown, so only banishment (any station) is offered."""
    corporal, banish = [], []
    accused = case.get("accused_id") or ""
    spec = jm.classify(case.get("crime"))
    crime = case.get("crime") or ""
    if conn is not None and accused:
        if not je._is_noble(conn, accused) \
                and spec["class"] in jm.CORPORAL_CLASSES \
                and int(spec["severity"]) <= jm.CORPORAL_MAX_SEVERITY:
            if _is_stocks_crime(crime):
                corporal.append("doom_stocks")
            if crime in jm.FLOG_CRIMES:
                corporal.append("doom_flog")
            if crime in jm.BRAND_CRIMES and _prior_guilty(conn, accused) >= 1:
                corporal.append("doom_brand")
        if not station_refusal(conn, case, "banish"):
            banish.append("doom_banish")
    elif conn is None and crime != "murder":
        banish.append("doom_banish")
    return corporal, banish


def corporal_pick(conn, case, spec, prior_guilty):
    """The keyed die's corporal doom for a guilty COMMONER, or None (then the
    old path: bot, wite, a term for the red hand). `prior_guilty` is the
    count BEFORE this finding. Nobles and the player: always None."""
    if not CORPORAL_DICE:
        return None
    accused = case.get("accused_id") or ""
    if not accused or je._is_noble(conn, accused):
        return None
    sev = int(spec["severity"])
    if spec["class"] not in jm.CORPORAL_CLASSES \
            or sev > jm.CORPORAL_MAX_SEVERITY:
        return None
    crime = case.get("crime") or ""
    if crime in jm.BRAND_CRIMES and int(prior_guilty) >= 1:
        return "brand"                       # a thief twice guilty
    r = h01(f"{case['id']}|corporal")
    if sev <= 3:
        return "stocks" if (_is_stocks_crime(crime)
                            and r < jm.CORPORAL_P) else None
    if sev <= 5:
        return "flog" if (crime in jm.FLOG_CRIMES
                          and r < jm.CORPORAL_P) else None
    return None


# ---------------------------------------------------------------------------
# who learns
# ---------------------------------------------------------------------------

def case_audience(conn, case, extra=()):
    """The moot's own people: the accuser, the wronged, those who SAW it, the
    county lord, and whoever else the caller names (the player when he judged).
    Bounded, never the accused, never the dead."""
    out = []

    def add(cid):
        if cid and cid != case.get("accused_id") and cid not in out \
                and _alive(conn, cid):
            out.append(cid)

    add(case.get("accuser_id"))
    add(case.get("victim_id"))
    try:
        from db import deeds
        did = je._deed_id_of(conn, case)
        if did:
            for c in deeds.seen_by(conn, did):
                add(c)
    except Exception as exc:
        print(f"[punish] witnesses unread: {exc}")
    try:
        lord = je._county_lord(conn, case.get("county_id") or "")[0]
        add(lord)
    except Exception:
        pass
    for c in extra or ():
        add(c)
    return out[:AUDIENCE_CAP]


def townsfolk(conn, county_id):
    """The souls of the county town (standing in it, its houses and rooms),
    capped and deterministic - church_court.parish_of is the one reader."""
    try:
        from db import church_court
        return church_court.parish_of(conn, county_id)
    except Exception as exc:
        print(f"[punish] townsfolk unread: {exc}")
        return []


def _learn_all(conn, case, cids, minute, deed_id=None):
    """Each of `cids` learns the case's deed via 'moot' (a court reading it
    out makes it public). Returns how many learned it NEW."""
    try:
        from db import deeds
    except Exception:
        return 0
    did = deed_id or je._deed_id_of(conn, case)
    if not did:
        return 0
    if not deed_id and not je.charge_names_doer(conn, case):
        # a charge laid on a soul the deed does not name (a suspect charged from an inquiry):
        # the court reads out the CHARGE (its judgement), never the deed - see charge_names_doer
        return 0
    n = 0
    for cid in cids:
        if cid == case.get("accused_id"):
            continue
        if deeds.learn(conn, cid, did, "moot", minute, queue=False):
            n += 1
    return n


# ---------------------------------------------------------------------------
# the effects
# ---------------------------------------------------------------------------

def apply_effect(conn, case, doom, d_ord, at_abs, by="lord"):
    """Do the thing a corporal / banishing doom IS. Idempotence is the
    caller's (apply_doom's doom_applied, _settle). {'ok': False, 'reason'}
    when the station rule or the player guard forbids it."""
    reason = station_refusal(conn, case, doom)
    if reason:
        return {"ok": False, "reason": reason}
    ensure_schema(conn)
    start = int(at_abs) if at_abs else int(d_ord) * 1440 + jm.MOOT_HOUR * 60
    judge_is_player = (by == "lord")
    extra = ()
    if judge_is_player:
        pid = _player_id(conn)
        extra = (pid,) if pid else ()
    if doom in ("stocks", "flog"):
        # PUBLIC JUSTICE (Living Towns P6, db/public_justice.py): the stocks and the lash are
        # done on the county town's green at noon of its next market day, before whoever is
        # there; the court's own people hear the doom now. A county with no town: at once.
        try:
            from db import public_justice
            staged = public_justice.stage(conn, case, doom, start, by)
        except Exception as exc:
            print(f"[punish] public staging skipped, done at once: {exc}")
            staged = None
        if staged:
            _learn_all(conn, case, case_audience(conn, case, extra), start)
            return staged
    if doom == "stocks":
        return _stocks(conn, case, start, extra)
    if doom == "flog":
        return _flog(conn, case, start, extra)
    if doom == "brand":
        return _brand(conn, case, start, extra)
    if doom == "banish":
        return _banish(conn, case, d_ord)
    return {"ok": False, "reason": "no such punishment"}


def _stocks(conn, case, start, extra, teach=True):
    accused = case["accused_id"]
    county = _county_for(conn, case, accused)
    town = _town_of(conn, county)
    until = start + jm.STOCKS_MIN
    prow = _one(conn, "MATCH (c:Character {id: $id})-[:LOCATED_IN]->(l:LocationNode) "
                      "RETURN l.id ORDER BY l.id LIMIT 1", {"id": accused})
    prior_loc = prow[0] if prow else ""
    conn.execute("MATCH (c:Character {id: $id}) SET c.stocks_until_min = $u",
                 {"id": accused, "u": int(until)})
    placed = ""
    if town:
        # KEPT PLACEMENT (walk-only law's exception, by design): the soul is
        # SET on the green - the town's own node, the open ground - and held
        # there by a goto order until the clock lets them go.
        _set_loc(conn, accused, town[0])
        placed = town[0]
        try:
            from db import order_engine
            order_engine.give_order(
                conn, accused, "goto", town[0], "the green",
                min(jm.STOCKS_MIN, order_engine.MAX_MINUTES), start,
                origin="stocks")
        except Exception as exc:
            print(f"[punish] stocks order skipped: {exc}")
    try:
        from db import drama_engine as de
        de.bump_pin_epoch()
    except Exception:
        pass
    learned = 0
    if teach:     # a staged stocks is taught by public_justice.record_seen: who was THERE
        folk = townsfolk(conn, county) if county else []
        audience = list(dict.fromkeys(case_audience(conn, case, extra) + folk))
        learned = _learn_all(conn, case, audience, start)
    return {"ok": True, "days": 0, "placed": placed, "until": int(until),
            "learned": learned, "prior_loc": prior_loc}


def _flog(conn, case, start, extra, teach=True):
    accused = case["accused_id"]
    row = _one(conn, "MATCH (c:Character {id: $id}) "
                     "RETURN coalesce(c.health, 100)", {"id": accused})
    health = int(row[0]) if row else 100
    new = health if health <= jm.FLOG_HEALTH_FLOOR \
        else max(jm.FLOG_HEALTH_FLOOR, health - jm.FLOG_HEALTH)
    conn.execute("MATCH (c:Character {id: $id}) SET c.health = $h",
                 {"id": accused, "h": int(new)})
    try:
        from db import conditions
        conditions.add(conn, accused, "wound", 2, int(start),
                       source="flog", detail="lash marks across the back",
                       hp_cost=0)
    except Exception as exc:
        print(f"[punish] flogging wound skipped: {exc}")
    learned = (_learn_all(conn, case, case_audience(conn, case, extra), start)
               if teach else 0)
    return {"ok": True, "days": 0, "health": int(new), "learned": learned}


def _brand(conn, case, start, extra):
    accused = case["accused_id"]
    row = _one(conn, "MATCH (c:Character {id: $id}) "
                     "RETURN coalesce(c.visible_traits, [])", {"id": accused})
    traits = list(row[0] or []) if row else []
    if jm.BRANDED_TRAIT not in traits:
        traits.append(jm.BRANDED_TRAIT)
        conn.execute("MATCH (c:Character {id: $id}) SET c.visible_traits = $t",
                     {"id": accused, "t": traits})
    learned = _learn_all(conn, case, case_audience(conn, case, extra), start)
    return {"ok": True, "days": 0, "learned": learned}


def _nearest_other_town(conn, county):
    """(settlement id, county id) of the nearest OTHER county's town; a
    county with no town yields its first hideout. None when there is no
    other county to run to."""
    me = _one(conn, "MATCH (c:LocationNode {id: $c}) RETURN c.x, c.y",
              {"c": county}) if county else None
    rows = _rows(conn, "MATCH (c:LocationNode) WHERE c.type = 'County' "
                       "RETURN c.id, c.x, c.y ORDER BY c.id")
    cands = []
    for cid, x, y in rows:
        if cid == county:
            continue
        if me and me[0] is not None and x is not None:
            d = (float(x) - float(me[0])) ** 2 + (float(y) - float(me[1])) ** 2
        else:
            d = 0.0
        cands.append((d, cid))
    cands.sort()
    for _d, cid in cands[:12]:
        town = _town_of(conn, cid)
        if town:
            return town[0], cid
        wild = _one(conn, "MATCH (co:LocationNode {id: $c})-[:CONTAINS*1..3]->"
                          "(l:LocationNode) WHERE l.name CONTAINS 'Hideout' "
                          "RETURN l.id ORDER BY l.id", {"c": cid})
        if wild:
            return wild[0], cid
    return None


def _banish(conn, case, d_ord):
    accused = case["accused_id"]
    county = _county_for(conn, case, accused)
    dest = _nearest_other_town(conn, county)
    # THE ONE banishment door (crime_actions.banish: post, hearth, bed and
    # the durable home all go) — the court only chooses WHERE: the nearest
    # other county's town.
    from db import crime_actions as _ca_b
    _ca_b.banish(conn, accused, d_ord, dest=dest[0] if dest else None)
    try:
        from db import order_engine
        order_engine.clear(conn, accused)
    except Exception:
        pass
    try:
        from db import drama_engine as de
        de.bump_pin_epoch()
    except Exception:
        pass
    return {"ok": True, "days": 0, "county": county,
            "to": dest[0] if dest else "", "to_county": dest[1] if dest else ""}


# ---------------------------------------------------------------------------
# the moot's die: speak a corporal doom at a sitting
# ---------------------------------------------------------------------------

_SPOKEN = {
    "stocks": "a day in the stocks, on the green",
    "flog": "the lash, before the moot",
    "brand": "the brand, for all to read",
    "banish": "banishment from the county",
}


def speak(conn, case, doom, county_id, d_ord, events, court):
    """The keyed die's corporal doom (justice_engine._doom_guilty calls this
    for a guilty commoner): the effect, the case settled with the doom
    written on it, word of it to the lord. None when the effect refused (the
    caller falls back to the old path)."""
    at = int(d_ord) * 1440 + jm.MOOT_HOUR * 60
    res = apply_effect(conn, case, doom, d_ord, at, by=court)
    if not res.get("ok"):
        return None
    extra = {k: v for k, v in res.items()
             if k in ("until", "placed", "to", "at", "staged")}
    extra.update({"days": 0, "owed": 0})
    je._settle(conn, case, doom, d_ord, extra, by=court)
    accused = case["accused_id"]
    if not res.get("told"):     # a staged doom's own word (public_justice.tell_lord) says it
        je._court_word(
            conn, case, county_id, d_ord,
            f"{je._the_court(court).capitalize()} found against {_tok(accused)} "
            f"in the matter of the {jm.case_word(case['crime'])}: "
            f"{_SPOKEN[doom]}.")
    return (je.case_of(conn, case["id"])["detail_obj"].get("doom") or {})


# ---------------------------------------------------------------------------
# the clock: the stocks open
# ---------------------------------------------------------------------------

def in_stocks(conn, cid, now_min):
    ensure_schema(conn)
    row = _one(conn, "MATCH (c:Character {id: $id}) "
                     "RETURN coalesce(c.stocks_until_min, 0)", {"id": cid})
    return bool(row) and int(row[0]) > int(now_min)


def _clear_origin_order(conn, cid, origin):
    try:
        from db import order_engine
        rec = order_engine._load(conn).get(cid) or {}
        if rec.get("origin") == origin:
            order_engine.clear(conn, cid)
    except Exception:
        pass


def _set_loc(conn, cid, loc_id):
    conn.execute("MATCH (c:Character {id: $id})-[r:LOCATED_IN]->(:LocationNode) DELETE r",
                 {"id": cid})
    conn.execute("MATCH (c:Character {id: $id}), (l:LocationNode {id: $l}) "
                 "CREATE (c)-[:LOCATED_IN]->(l)", {"id": cid, "l": loc_id})


def _valid_loc(conn, loc_id, cur_loc):
    return bool(loc_id and loc_id != cur_loc
                and _one(conn, "MATCH (l:LocationNode {id: $l}) RETURN l.id", {"l": loc_id}))


def _restore_stocks_home(conn, cid, *, locations=None, catchup=False,
                         spec_type="public_justice"):
    """Restore durable `LOCATED_IN` after stocks/pardon (OI-977): home_anchor_at ->
    spectacle prior_loc -> c.home_id. On catch-up, also move live `locations[cid]` home."""
    crow = _one(conn, "MATCH (c:Character {id: $id})-[:LOCATED_IN]->(l:LocationNode) "
                      "RETURN l.id ORDER BY l.id LIMIT 1", {"id": cid})
    cur_loc = crow[0] if crow else ""
    anchor = ""
    if cur_loc:
        try:
            from db import journey_runtime
            anchor = journey_runtime.home_anchor_at(conn, cid, cur_loc) or ""
        except Exception:
            anchor = ""
    if not anchor:
        srow = _one(conn,
                    "MATCH (e:EventNode) WHERE e.type = $t AND e.subject_id = $c "
                    "RETURN e.detail ORDER BY e.abs_minute DESC, e.id DESC LIMIT 1",
                    {"t": spec_type, "c": cid})
        try:
            pl = (json.loads(srow[0]) or {}).get("prior_loc") if (srow and srow[0]) else ""
            if _valid_loc(conn, pl, cur_loc):
                anchor = pl
        except Exception:
            pass
    if not anchor:
        try:
            hrow = _one(conn, "MATCH (c:Character {id: $id}) RETURN coalesce(c.home_id, '')",
                        {"id": cid})
            hid = hrow[0] if hrow else ""
            if _valid_loc(conn, hid, cur_loc):
                anchor = hid
        except Exception:
            pass
    if anchor and anchor != cur_loc:
        _set_loc(conn, cid, anchor)
    if catchup and anchor:
        if locations is None:
            locations = _live_guard()[1]
        if isinstance(locations, dict):
            locations[cid] = anchor
    return anchor


def release_stocks(conn, now_min, locations=None):
    """Open every pair of stocks whose time has run: lift the hold order, restore durable
    `LOCATED_IN` home (OI-977), and on catch-up (`now_min > until + 30`) also move live
    `locations[cid]` home. Returns the released ids."""
    ensure_schema(conn)
    out = []
    now_i = int(now_min)
    for cid, until_min in _rows(
            conn, "MATCH (c:Character) WHERE coalesce(c.stocks_until_min, 0) "
                  "> 0 AND c.stocks_until_min <= $n "
                  "RETURN c.id, c.stocks_until_min ORDER BY c.id",
            {"n": now_i}):
        conn.execute("MATCH (c:Character {id: $id}) SET c.stocks_until_min = 0",
                     {"id": cid})
        _clear_origin_order(conn, cid, "stocks")
        _restore_stocks_home(conn, cid, locations=locations,
                             catchup=(now_i > int(until_min or 0) + 30))
        out.append(cid)
    if out:
        _bump_epochs()
    return out


# ---------------------------------------------------------------------------
# the public hanging
# ---------------------------------------------------------------------------

def next_dawn(base_min):
    """The first dawn (jm.EXECUTION_HOUR) strictly after `base_min`."""
    day = int(base_min) // 1440
    dawn = day * 1440 + jm.EXECUTION_HOUR * 60
    return dawn if dawn > int(base_min) else dawn + 1440


def exec_event_id(case_id):
    return f"ev_exec_{case_id}"


def is_condemned(case):
    """Is this a settled case whose rope is still waiting for its dawn?"""
    detail = (case or {}).get("detail_obj") or {}
    doom = detail.get("doom") or {}
    return (case or {}).get("state") == "settled" \
        and doom.get("kind") == "condemned" \
        and bool((detail.get("execution") or {}).get("event_id"))


def _exec_row(conn, ev_id):
    row = _one(conn, "MATCH (e:EventNode {id: $id}) "
                     "RETURN e.state, e.subject_id, e.abs_minute, e.detail",
               {"id": ev_id})
    if not row:
        return None
    try:
        det = json.loads(row[3] or "{}") or {}
    except Exception:
        det = {}
    return {"id": ev_id, "state": row[0], "subject_id": row[1],
            "abs_minute": int(row[2] or 0), "detail": det}


def condemn(conn, case, d_ord, at_abs, by="lord", events_out=None):
    """The player's rope, deferred to the next dawn: the condemned waits in
    the cell, the beat is minted on the green, the case is settled as
    'condemned'. {'ok': False} (the caller then hangs at once) when the
    accused is the player (his rope is outlawry, justice_engine._execute)."""
    accused = case["accused_id"]
    if je._is_player_cid(conn, accused):
        return {"ok": False, "reason": "the lord is outlawed, not hanged"}
    base = int(at_abs) if at_abs else int(d_ord) * 1440 + jm.MOOT_HOUR * 60
    dawn = next_dawn(base)
    county = _county_for(conn, case, accused)
    town = _town_of(conn, county)
    ev_id = exec_event_id(case["id"])
    fort_id = case.get("fort_id") or ""
    # the cell, as a gaol doom stages it
    carrier = je._load_carrier(conn, case.get("event_id"))
    if carrier and fort_id:
        try:
            from db import drama_engine as de
            de.apply_gaol(conn, fort_id, carrier, accused, base, None, days=2)
        except Exception as exc:
            print(f"[punish] condemned cell staging skipped: {exc}")
    je._apply_gaol_dismissal(conn, case, accused, d_ord)
    judge = _player_id(conn) if by == "lord" else ""
    if not judge:
        # the shire's rope (Living Towns P6): its sheriff is the judge of record
        # (justice_engine._judge_of) - the town judges HIM for it, and the lord may not
        # pardon what he did not doom (condemned_case_for_judge reads judge_id)
        judge = je._judge_of(conn, case, by) or ""
    execution = {"event_id": ev_id, "dawn": int(dawn),
                 "judge_id": judge or "", "town": town[0] if town else "",
                 "by": by}
    # The case is settled as 'condemned' (the Moot Roll already words it:
    # "condemned, held for the rope"). NOT je._settle: that opens the cell
    # (_let_out_of_cell) and the condemned must stay shut in until the dawn.
    detail = case.get("detail_obj") or {}
    detail["doom_applied"] = True
    detail["doom"] = {"kind": "condemned", "by": by, "day": int(d_ord),
                      "days": 1, "dawn": int(dawn), "event_id": ev_id}
    detail["execution"] = execution
    case["detail_obj"] = detail
    je._set_case(conn, case["id"], state="settled", detail=json.dumps(detail))
    try:
        from db import deeds
        did = je._deed_id_of(conn, case)
        if did:
            _abs, _by = deeds.outcome_of_doom("condemned", {})
            deeds.set_outcome(conn, did, "condemned", absolved=_abs,
                              absolved_by=_by)
    except Exception as exc:
        print(f"[punish] condemned outcome skipped: {exc}")
    # held in the cell until the day AFTER the dawn: the daily pass runs the
    # rope (day_pass) before it opens the doors (_gaol_release)
    conn.execute("MATCH (c:Character {id: $id}) SET c.gaoled_until_day = $d",
                 {"id": accused, "d": int(dawn) // 1440 + 1})
    if not _one(conn, "MATCH (e:EventNode {id: $id}) RETURN e.id",
                {"id": ev_id}):
        name = _one(conn, "MATCH (c:Character {id: $id}) RETURN c.name",
                    {"id": accused})
        conn.execute(
            "CREATE (e:EventNode {id: $id, description: $descr, "
            "type: $type, fort_id: $fort, room_id: $room, room_name: $rn, "
            "subject_id: $subj, target_id: '', thread_id: '', "
            "template_key: $tmpl, state: 'scheduled', juiciness: 9, "
            "is_public: true, abs_minute: $abs, duration_min: 30, "
            "created_date: $day, rumor_t0: 0, detail: $detail})",
            {"id": ev_id, "descr": f"{(name[0] if name else 'A soul')} "
                                   f"is to be hanged at dawn.",
             "type": EXEC_TYPE, "fort": fort_id,
             "room": town[0] if town else "", "rn": town[1] if town else "",
             "subj": accused, "tmpl": EXEC_TEMPLATE, "abs": int(dawn),
             "day": datetime.date.fromordinal(max(1, int(dawn) // 1440)),
             "detail": json.dumps({"case_id": case["id"],
                                   "county_id": county, **execution})})
    if by == "shire":
        # the shire's rope on the public record (justice_engine._record_far_judgement: no one taught here;
        # the lord holds it when word of it reaches him - the sheriff's letter below, or the sitting's)
        je._record_far_judgement(conn, case, "condemned", d_ord, by)
    # PUBLIC JUSTICE (Living Towns P6): the green's crowd gathers for the dawn
    # (public_justice reads this node), and a rope set in the lord's county by
    # another's hand is told to him (the sheriff writes)
    try:
        from db import public_justice
        public_justice.bump()
        public_justice.tell_lord(conn, ev_id, deed_id=case.get("_judgement_deed") or None)
    except Exception as exc:
        print(f"[punish] word of the rope skipped: {exc}")
    return {"ok": True, "days": 1, "dawn": int(dawn), "event_id": ev_id}


def pending_for(conn, cid):
    """The waiting rope for this soul: {'event_id','case_id','judge_id',
    'dawn'} or None."""
    row = _one(conn, "MATCH (e:EventNode) WHERE e.type = $t AND "
                     "e.state = 'scheduled' AND e.subject_id = $c "
                     "RETURN e.id ORDER BY e.abs_minute, e.id",
               {"t": EXEC_TYPE, "c": cid})
    if not row:
        return None
    ev = _exec_row(conn, row[0])
    if not ev:
        return None
    d = ev["detail"]
    return {"event_id": ev["id"], "case_id": d.get("case_id") or "",
            "judge_id": d.get("judge_id") or "", "dawn": ev["abs_minute"]}


def staged_event_id(case_id):
    return f"ev_pj_{case_id}"


def _now_min_or_clock(conn, now_min):
    if now_min is not None and int(now_min) > 0:
        return int(now_min)
    try:
        from db import drama_engine as de
        return int(de.now_abs(conn))
    except Exception:
        return 0


def is_pardonable_staged(conn, case, now_min=None):
    """True when `case` is a settled staged stocks/pillory or flogging that may still
    be pardoned (OI-1070): `ev_pj_<case_id>` is 'scheduled', OR doom == 'stocks' is
    'occurred' while `stocks_until_min > now_min`."""
    if not case or case.get("state") != "settled":
        return False
    det = case.get("detail_obj") or {}
    doom = det.get("doom") or {}
    dkind = doom.get("kind") or ""
    if dkind not in ("stocks", "flog"):
        return False
    ev_id = doom.get("staged") or staged_event_id(case["id"])
    ev = _exec_row(conn, ev_id)
    if not ev:
        return False
    cid = case.get("accused_id") or ev["subject_id"]
    if not (cid and _alive(conn, cid)):
        return False
    if ev["state"] == "scheduled":
        return True
    if dkind == "stocks" and ev["state"] == "occurred":
        return bool(in_stocks(conn, cid, _now_min_or_clock(conn, now_min)))
    return False


def _bump_epochs():
    for mod, fn in (("public_justice", "bump"), ("drama_engine", "bump_pin_epoch")):
        try:
            getattr(__import__(f"db.{mod}", fromlist=[fn]), fn)()
        except Exception:
            pass


def _finish_pardon(conn, case, by, at_abs, d_ord, judge_fallback, extra_doom=None,
                   extra_detail=None):
    """Shared tail for pardon_condemned & pardon_staged: rewrite doom, crime deed
    outcome, regard bump, and public `judgement` pardon deed."""
    accused = case["accused_id"]
    detail = case.get("detail_obj") or {}
    if extra_detail:
        detail.update(extra_detail)
    doom_d = {"kind": "pardon", "by": by, "paid": 0, "owed": 0,
              "days": 0, "minute": int(at_abs)}
    if extra_doom:
        doom_d.update(extra_doom)
    detail["doom"] = doom_d
    detail["doom_applied"] = True
    case["detail_obj"] = detail
    je._set_case(conn, case["id"], state="settled", detail=json.dumps(detail))
    try:
        from db import deeds
        did = je._deed_id_of(conn, case)
        if did:
            _abs, _by = deeds.outcome_of_doom("pardon", {})
            deeds.set_outcome(conn, did, "pardon", absolved=_abs, absolved_by=_by)
    except Exception as exc:
        print(f"[punish] pardon outcome skipped: {exc}")
    actor = (_player_id(conn) if by == "lord" else "") or judge_fallback or ""
    lord_cid = actor or je._soke_lord(conn, case.get("fort_id") or "")[0] or ""
    if not lord_cid and case.get("county_id"):
        lord_cid = je._county_lord(conn, case["county_id"])[0] or ""
    je._bump_regard(conn, accused, lord_cid, "pardon")
    try:
        from db import town_court, deeds
        _prev = deeds.get(conn, f"deed_judgement_{case['id']}") or {}
        _court = ("court:town" if (case.get("court") == "town"
                                   or "court:town" in (_prev.get("facts") or ()))
                  else "court:keep")
        town_court.record_judgement(
            conn, case, "pardon", actor or lord_cid or "",
            int(at_abs) or d_ord * 1440, [_court],
            fort_id=case.get("fort_id") or "", county_id=case.get("county_id") or "")
    except Exception as exc:
        print(f"[punish] pardon record skipped: {exc}")
    return {"ok": True, "doom": "pardon", "paid": 0, "owed": 0, "days": 0,
            "word": jm.case_word(case["crime"]), "kind": "pardon"}


def pardon_staged(conn, case, by="lord", at_abs=0):
    """Pardon a staged stocks/pillory or flogging (OI-1070)."""
    if not is_pardonable_staged(conn, case, now_min=at_abs or None):
        return {"ok": False, "reason": "the punishment has already been done"}
    accused = case["accused_id"]
    doom_prev = (case.get("detail_obj") or {}).get("doom") or {}
    ev_id = doom_prev.get("staged") or staged_event_id(case["id"])
    ev = _exec_row(conn, ev_id)
    d_ord = max(1, int(at_abs or ev["abs_minute"]) // 1440)
    conn.execute("MATCH (e:EventNode {id: $id}) SET e.state = 'pardoned'", {"id": ev_id})
    if ev["state"] == "occurred" and doom_prev.get("kind") == "stocks":
        conn.execute("MATCH (c:Character {id: $id}) SET c.stocks_until_min = 0", {"id": accused})
        _clear_origin_order(conn, accused, "stocks")
        _restore_stocks_home(conn, accused, catchup=False)
    _bump_epochs()
    return _finish_pardon(conn, case, by, at_abs, d_ord, ev["detail"].get("judge_id") or "",
                          extra_doom={"remitted": doom_prev.get("kind") or ""})


def pardonable_for(conn, actor_id, cid, now_min=None, case_id=None):
    """Pardonable staged punishment (rope, stocks/pillory, flog) for `cid` that `actor_id`
    may pardon (own judgement anywhere OR directly held county prerogative, OI-1070)."""
    if not (actor_id and cid and _alive(conn, cid)):
        return None
    from db import public_justice as pj
    cands = []
    for typ, states in ((EXEC_TYPE, ["scheduled"]),
                        (pj.SPECTACLE_TYPE, ["scheduled", "occurred"])):
        for (ev_id,) in _rows(
                conn, "MATCH (e:EventNode) WHERE e.type = $t AND e.state IN $st "
                      "AND e.subject_id = $c RETURN e.id ORDER BY e.abs_minute, e.id",
                {"t": typ, "st": states, "c": cid}):
            ev = _exec_row(conn, ev_id)
            if not ev:
                continue
            d = ev["detail"]
            kase = je.case_of(conn, d.get("case_id") or "") if d.get("case_id") else None
            if not kase:
                continue
            ok = (is_condemned(kase) if typ == EXEC_TYPE
                  else is_pardonable_staged(conn, kase, now_min=now_min))
            if not ok or not may_pardon(conn, actor_id, judge_id=d.get("judge_id") or "",
                                        county_id=d.get("county_id") or "", case=kase):
                continue
            doom = "hang" if typ == EXEC_TYPE else (d.get("doom") or "stocks")
            pkind = ("hang" if typ == EXEC_TYPE
                     else (d.get("prop_kind") or pj.prop_kind_for(doom, kase.get("crime") or d.get("crime") or "")))
            cands.append({"case": kase, "kind": doom, "prop_kind": pkind, "event_id": ev_id})
    if not cands:
        return None
    if case_id:
        for item in cands:
            if item["case"]["id"] == case_id:
                return item
    return cands[0]


def condemned_case_for_judge(conn, judge_id, cid, now_min=None):
    """The condemned or staged-punishment case `judge_id` may still pardon with `cid`."""
    info = pardonable_for(conn, judge_id, cid, now_min=now_min)
    return info["case"] if info else None


def pardon_condemned(conn, case, by="lord", at_abs=0):
    """apply_doom's 'pardon' over a CONDEMNED case: drop the beat, open cell / lift walkout."""
    accused = case["accused_id"]
    if not accused or not _alive(conn, accused):
        return {"ok": False, "reason": "the condemned is already dead"}
    ex = (case.get("detail_obj") or {}).get("execution") or {}
    ev_id = ex.get("event_id") or exec_event_id(case["id"])
    ev = _exec_row(conn, ev_id)
    if not ev or ev["state"] != "scheduled":
        return {"ok": False, "reason": "the rope has already been done"}
    d_ord = max(1, int(at_abs or ev["abs_minute"]) // 1440)
    conn.execute("MATCH (e:EventNode {id: $id}) SET e.state = 'pardoned'", {"id": ev_id})
    conn.execute("MATCH (c:Character {id: $id}) SET c.gaoled_until_day = 0", {"id": accused})
    carrier = je._load_carrier(conn, case.get("event_id"))
    if carrier and (carrier["detail_obj"].get("gaol") or {}).get("cid") == accused:
        try:
            from db import drama_engine as de
            carrier["detail_obj"]["gaol"]["until"] = 0
            de._save_detail(conn, carrier)
        except Exception as exc:
            print(f"[punish] cell staging not lifted: {exc}")
    je._let_out_of_cell(conn, accused, d_ord)
    try:
        from db import dungeon
        rec = ((dungeon.load_state(conn).get("p") or {}).get(accused) or {}) if dungeon.edge_of(conn, accused) else {}
        did = je._deed_id_of(conn, case)
        if rec and ((did and rec.get("deed_id") == did) or rec.get("case") == case["id"]):
            dungeon.release(conn, accused, "pardoned", d_ord)
    except Exception as exc:
        print(f"[punish] condemned dungeon release skipped: {exc}")
    _clear_origin_order(conn, accused, "hang_walkout")
    if ev["detail"].get("walked_out"):
        _restore_stocks_home(conn, accused, catchup=False, spec_type=EXEC_TYPE)
    _bump_epochs()
    return _finish_pardon(conn, case, by, at_abs, d_ord, ex.get("judge_id") or "",
                          extra_detail={"execution": dict(ex, state="pardoned")})


def _live_guard():
    """(blocked ids, location mirror) from the running game, or empties."""
    try:
        import mainref
        m = mainref.live_main()
        if m:
            return (set(getattr(m, "active_parley_members", None) or []),
                    getattr(m, "character_locations", None))
    except Exception:
        pass
    return set(), None


def fire_due_executions(conn, now_min, blocked=None, locations=None):
    """Hang every condemned soul whose dawn has come. Idempotent; a soul in a
    live parley is left for the next call (the queue never drops a fate).
    Returns the ids hanged."""
    due = _rows(conn, "MATCH (e:EventNode) WHERE e.type = $t AND "
                      "e.state = 'scheduled' AND e.abs_minute <= $n "
                      "RETURN e.id ORDER BY e.abs_minute, e.id",
                {"t": EXEC_TYPE, "n": int(now_min)})
    if not due:
        return []
    if blocked is None:
        blocked, live_loc = _live_guard()
        locations = locations if locations is not None else live_loc
    out = []
    for (ev_id,) in due:
        ev = _exec_row(conn, ev_id)
        if not ev or ev["state"] != "scheduled":
            continue
        cid = ev["subject_id"]
        if cid in (blocked or ()):
            continue
        d = ev["detail"]
        case = je.case_of(conn, d.get("case_id") or "")
        if not _alive(conn, cid):
            conn.execute("MATCH (e:EventNode {id: $id}) SET e.state = 'stale'",
                         {"id": ev_id})
            continue
        # OI-1067: place the condemned on the county town's green BEFORE kill() so bodies.py
        # lays any fallen corpse (LIES_IN) on the green at the gallows, never in the dungeon.
        town = d.get("town") or ""
        if town:
            _clear_origin_order(conn, cid, "hang_walkout")
            _set_loc(conn, cid, town)
            if isinstance(locations, dict):
                locations[cid] = town
        try:
            from db.death_engine import kill
            r = kill(conn, cid, "execution", at_minute=ev["abs_minute"],
                     locations=locations, blocked=None)
        except Exception as exc:
            print(f"[punish] the rope fell to the cell: {exc}")
            continue
        conn.execute("MATCH (e:EventNode {id: $id}) SET e.state = 'occurred'",
                     {"id": ev_id})
        try:
            from db import public_justice
            public_justice.bump()
        except Exception:
            pass
        if not r or r.get("deferred"):
            continue
        if town:
            try:
                from db import public_justice as _pj_ex
                gspot = _pj_ex.spot_for_town(town)
                if gspot is not None:
                    conn.execute(
                        "MATCH (c:Character {id: $c})-[r:LIES_IN]->(l:LocationNode {id: $t}) "
                        "SET r.place = $p",
                        {"c": cid, "t": town, "p": f"spot:{gspot[0]:.2f},{gspot[1]:.2f}"})
            except Exception as exc:
                print(f"[punish] gallows body spot skipped: {exc}")
        conn.execute("MATCH (c:Character {id: $id}) "
                     "SET c.gaoled_until_day = 0", {"id": cid})
        out.append(cid)
        _after_hanging(conn, case, cid, ev, now_min=now_min, locations=locations)
    return out


def _after_hanging(conn, case, cid, ev, now_min=None, locations=None):
    """The doom written as carried out, and the green learns of it. `now_min` is when the rope is
    DONE (a catch-up from a jump runs it days after its dawn): the live street counts as the
    eyewitnesses only while the crowd's hour is on (public_justice.witnesses), never days later."""
    minute = ev["abs_minute"]
    d_ord = minute // 1440
    if case:
        detail = case.get("detail_obj") or {}
        doom = dict(detail.get("doom") or {})
        doom.update({"kind": "executed", "day": d_ord})
        detail["doom"] = doom
        detail["execution"] = dict(detail.get("execution") or {},
                                   state="done")
        case["detail_obj"] = detail
        je._set_case(conn, case["id"], detail=json.dumps(detail))
        try:
            from db import deeds
            did = je._deed_id_of(conn, case)
            if did:
                deeds.set_outcome(conn, did, "executed", absolved=False,
                                  absolved_by="")
        except Exception as exc:
            print(f"[punish] hanging outcome skipped: {exc}")
        county = ev["detail"].get("county_id") or case.get("county_id") or ""
        # PUBLIC JUSTICE (Living Towns P6): the green learns it by being THERE -
        # the crowd the town sent and whoever stood on its street (the lord too)
        # see the rope ('saw' the public_punishment deed, the crime cried) - and
        # the court's own people hear it; the rest of the county by the Word.
        seen = []
        try:
            from db import public_justice
            seen = list(public_justice.on_hanging(
                conn, ev, case, minute if now_min is None else now_min,
                locations=locations).get("witnesses") or [])
        except Exception as exc:
            print(f"[punish] the green's witnesses skipped: {exc}")
        present = list(dict.fromkeys(
            case_audience(conn, case, (ev["detail"].get("judge_id"),)) + seen))
        _learn_all(conn, case, present, minute)
        # the beneficiaries' resentment lands with the rope, not the sentence
        # (a pardon before dawn has nothing to undo); judged_by is on the case
        try:
            je._wrong_glad(conn, case["id"], "hang",
                           ev["detail"].get("by") or "lord")
        except Exception as exc:
            print(f"[punish] glad wronged by the hanging skipped: {exc}")
        try:
            from db import deeds
            _learn_all(conn, case, present, minute,
                       deed_id=deeds.death_id(cid))
        except Exception as exc:
            print(f"[punish] death deed not read out: {exc}")
        je._court_word(
            conn, case, county, d_ord,
            f"{_tok(cid)} was hanged at dawn on the green in the matter of "
            f"the {jm.case_word(case['crime'])}: the rope, and unhallowed "
            f"ground.")


# ---------------------------------------------------------------------------
# the hooks
# ---------------------------------------------------------------------------

_last_tick = {"min": -10 ** 9}
TICK_EVERY_MIN = 5          # the per-tick hook looks this often, no oftener


def day_pass(conn, d_ord, events=None):
    """The daily pass (justice_engine._day_pass, before the gaol release):
    stocks that have run out open, ropes whose dawn is behind us are done.
    A pure function of (world-now, d_ord): N daily passes == one N-day jump."""
    run_due(conn, int(d_ord) * 1440)


def run_due(conn, now_min, locations=None):
    """Open expired stocks, walk out due dawn hangings, and execute due ropes."""
    from db import public_justice
    for label, fn in (
        ("the green's stocks and lash not done", lambda: public_justice.fire_due(conn, now_min, locations=locations)),
        ("stocks not opened", lambda: release_stocks(conn, now_min, locations=locations)),
        ("the dawn's walkout not staged", lambda: public_justice.stage_hanging_walkout(conn, now_min, locations=locations)),
        ("the dawn's ropes not done", lambda: fire_due_executions(conn, now_min, locations=locations)),
    ):
        try:
            fn()
        except Exception as exc:
            print(f"[punish] {label}: {exc}")


def on_tick(conn, fort_id=None):
    """The per-tick hook (drama_engine.on_tick): the minute a pair of stocks
    runs out or a dawn comes, it is done. Cheap: one look every few minutes."""
    try:
        from db import drama_engine as de
        now = de.now_abs(conn)
    except Exception:
        return
    if now >= _last_tick["min"] and now - _last_tick["min"] < TICK_EVERY_MIN:
        return
    _last_tick["min"] = now
    run_due(conn, now)
