"""RAIDS BURN HOUSES, THE BURNT-OUT FIND REFUGE, THEY REBUILD (town-layout epic, package P9;
logs/townlay/PLAN_E.md R13-R15, PLAN_D.md sections T3, U and V; evidence logs/townlay/out_H1.json).

THE USER (11-14): "I think raids should burn houses, and increase unrest. The people who lived there
would have to move. That goes as a line in their memories. Should their family work in the castle, the
servant should find out through letter so there is real in-game consequences." And of the burnt-out: close
kin first, an empty house, the big roofs, the green; into the bailey while a raid lasts; rebuilding at once,
about two months given timber; the lord may grant the timber ("Sure!").

WHAT THIS MODULE IS. The aftermath of a burning, whoever lit it:

  burn_for_raid   the war engine's hook (war_engine._raid_pass, once, when the raiders land): the houses
                  burnt are in the place(s) of the raided county NEAREST THE RAIDERS' SIDE (villages before
                  a town; a WALLED town is spared), a handful - from the raid's riders against the county
                  defenders at hand (raid_house_count) - by town_growth._burn_houses, the ONE burning
                  function the ravaging host uses too. Unrest rises once, through bump_unrest.
  aftermath       for any burning (a raid's or a ravaging host's): the order of refuge (_refuge), the
                  record of the burning kept on the place (BLOB_BURNT: the fact survives until the soul is
                  spoken to), a memory line for each burnt-out soul, a LETTER to each close kin who serves
                  in a castle household, and the rebuild record of each burnt plot (BLOB_REBUILD).
  rebuild_step    town_growth's month: each burnt plot is rebuilt by its own record. REBUILD_LABOUR_DAYS of
                  labour at the full rate when the house holds its TIMBER, UNTIMBERED_RATE of it without;
                  the lord's grant of timber (grant_timber, a chip's server door) is real timber moved from
                  the county's store onto the record. The old 240-day wait is gone.
  raid_over       a raid's end sends the bailey's refugees on through the ordinary order.

EVERY RULE FROM THE PLAN, and where it is kept:
  * no toast and no instant word: the lord learns by the steward's account (town_growth.news_lines) and the
    raid's own word (the war_raid_in event text now names the houses), the servant by a letter that rides the
    post for real days, or - when it cannot be sent today - waits on the place (BLOB_LETTERS) for the month.
  * NO CANNED VOICE: the letter is a drafted letter (post_engine.create_letter draft purpose `kin_home`):
    this module hands the drafter FACTS only; the model writes the words. The memory lines are plain
    third-person facts, as every event memory is.
  * a v1 place has no plot states: nothing is burnt there (town_growth._v2_places); every field read here
    behaves as today when it is absent.
  * unrest goes through bump_unrest - ONE function - so the migration / place-wealth epic can re-point it to
    the settlement.
  * settler minting stays OFF (town_growth.SETTLERS_MINT).
Keyed arithmetic only - no dice, no global random, no clock: the same world gives the same fire.
"""
import json
import math
import sys

from db import town_growth as tg
from db import town_layout, town_plots

# --- the raid ------------------------------------------------------------------------------------
RAID_BURN_MAX = 6               # houses a raid burns at most: "a handful"; its strength against the defenders
                                # scales it (raid_house_count)
RAID_BURN_MIN = 1               # a raid that lands on a place with houses burns at least one
RAID_UNREST_BASE = 2            # county unrest a raid that burnt something raises, once ...
RAID_UNREST_PER_HOUSE = 1       # ... and this more for each house burnt (econ_war.RAVAGE_UNREST_DELTA is 5)
RAID_WORK_KEYS = ("stables", "granary", "muster_yard", "mill", "ind:smith")
RAID_WORK_DAMAGE = 30           # condition lost on 1 unfortified rural work when an unwalled raid burns
REFUSE_UNREST = 2               # the lord refuses the timber: unrest, once per house refused
BAILEY_FLEE_UNITS = 16.0        # map units (66.7 m): a place this near its county's castle flees to its bailey
                                # while a raid lasts (outings.OUTING_WALK_BOUND_UNITS: about two hours' walk)

# --- rebuilding -----------------------------------------------------------------------------------
REBUILD_LABOUR_DAYS = 60        # a house takes about two months of work, given its timber
UNTIMBERED_RATE = 0.25          # the share of that pace a household without timber manages (240 days: what the old
                                # wait was; it cuts and hauls what it can)
HOUSE_TIMBER = 4.0              # timber_load a house takes (a work's WORK_MATERIALS run 10-120)
BIG_ROOFS = ("Church", "Cathedral", "Chapel", "Shrine", "Monastery", "Poorhouse", "Infirmary",
             "Town Hall", "City Hall", "Guildhall")     # the order of the big roofs: the nave, the cloister,
                                                        # the poorhouse, the hall (pallets)

# --- the servant who hears ------------------------------------------------------------------------
BURN_NEWS_STRESS = 10           # the sorrow of the letter (affect.feel; capped by its daily budget)
LETTER_RETRY_DAYS = 60          # a letter the post could not take today is tried each month this long
BURNT_KEEP_DAYS = 400           # a burnt-out soul's record stays on the place this long after it is housed
NO_TIMBER_FACT = "The house is to be rebuilt; the household has no timber of its own yet."
TIMBER_GRANTED_FACT = "The house is to be rebuilt; timber for the rebuilding has been granted."
HOUSE_REBUILT_FACT = "The house has been rebuilt."
RAID_RAGING_FACT = "The raiders are still in the county."
RAID_OVER_FACT = "The raid is over and the raiders have gone."


# ----------------------------------------------------------------------------------------
# small reads
# ----------------------------------------------------------------------------------------
def _one(conn, q, p=None):
    rows = tg._rows(conn, q, p)
    return rows[0] if rows else None


def _name(conn, cid):
    r = _one(conn, "MATCH (c:Character {id: $id}) RETURN c.name", {"id": cid})
    return str(r[0]) if r and r[0] else "someone"


def _loc_name(conn, lid):
    r = _one(conn, "MATCH (s:LocationNode {id: $id}) RETURN s.name", {"id": lid}) if lid else None
    return str(r[0]) if r and r[0] else ""


def _now_min(conn):
    try:
        from db import drama_engine as de
        return int(de.now_abs(conn))
    except Exception:
        return 0


def _stamp(conn, d_ord):
    """The minute a burning's memory is written at: the day of the BURNING (a catch-up pass replays old days) at the
    game clock's minute of the day. A soul burnt out on two days has two memories."""
    return int(d_ord) * 1440 + (_now_min(conn) % 1440)


def _households(got):
    """The burnt-out as HOUSEHOLDS: the souls of each burnt house together (they lived under one roof and seek one)."""
    return [sorted(got["by_slot"].get(slot["i"], [])) for slot in got["slots"] if got["by_slot"].get(slot["i"])]


def _county_of_place(conn, sid):
    r = _one(conn, "MATCH (c:LocationNode)-[:CONTAINS]->(s:LocationNode {id: $s}) WHERE c.type = 'County' "
                   "RETURN c.id ORDER BY c.id", {"s": sid})
    return r[0] if r else None


def _xy(conn, lid):
    r = _one(conn, "MATCH (l:LocationNode {id: $id}) RETURN l.x, l.y", {"id": lid})
    if r and r[0] is not None and r[1] is not None:
        return float(r[0]), float(r[1])
    return None


def layout_walled(lay):
    """A v2 layout's walls STAND (P4b): an unwalled-at-birth town carries its dormant line with
    `built` False - the wall it will have if it is raised (P10), which saves nobody yet. An old
    layout's walls carry no `built`: they were only ever drawn for a walled place."""
    w = lay.get("walls") if isinstance(lay, dict) else None
    return bool(w) and w.get("built", True) is not False


def is_walled(blob, conn=None, sid=None, typ=None, name=None):
    """A WALLED town is not burnt by a raid (PLAN_D U2 / P5). Walled = a wall raised later by the town-wall work
    (package P10 sets `walls_built` on the Settlement blob) OR a v2 layout that has its walls from birth (the
    town plan's `walls` record; None when the place has none). A Village is never walled at birth (db/town_plan
    builds walls only for City, or Town when walled), so its layout is never redrawn here. When an uncached
    Settlement layout is drawn for this test, ensure_layout_geometry saves it so the burn reuses it."""
    if (blob or {}).get("walls_built"):
        return True
    if (town_plots.blob_wall_level(blob) or 0) >= 1:
        return True                                 # the town-wall work's own store (an unvisited town too)
    if typ == "Village":
        return False
    if conn is None or not sid or not town_layout.is_v2(blob):
        return False
    try:
        db_blob = None
        if typ is None:
            db_blob, typ, db_name = town_plots._node(conn, sid)
            if name is None:
                name = db_name
        if typ == "Village" or town_layout.kind_for(typ, blob, name or "") == "Village":
            return False
        from db import generate_on_demand as god
        lay = god.load_cached_layout(sid)
        if not town_layout.is_v2_layout(lay):
            if db_blob is None:
                db_blob, _t, _n = town_plots._node(conn, sid)
            if lay is None and town_layout.is_v2(db_blob) and blob == db_blob:
                lock = tg._gen_lock()
                if lock is not None:
                    with lock:
                        lay, _gen = god.ensure_layout_geometry(conn, sid)
                else:
                    lay, _gen = god.ensure_layout_geometry(conn, sid)
            else:
                lay = town_plots._layout_for(conn, sid, blob, typ=typ, name=name)
        return layout_walled(lay)
    except Exception as exc:
        print(f"[raid_burn] walls of {sid} unread: {exc}")
        return False


def _player_id(conn):
    r = _one(conn, "MATCH (c:Character) WHERE 'Player' IN c.roles RETURN c.id ORDER BY c.id")
    return r[0] if r else None


def _county_lord(conn, county):
    """The living holder of the county's Count title (db/lieges.holder_of), else None."""
    try:
        from db import lieges, manpower
        tid = manpower.title_of_county(conn, county)
        return lieges.holder_of(conn, tid) if tid else None
    except Exception:
        return None


def _county_title(conn, county):
    try:
        from db import manpower
        return manpower.title_of_county(conn, county) or ""
    except Exception:
        return ""


def _castle_beside(conn, sid, county):
    """The Fortification of the place's county when it stands within BAILEY_FLEE_UNITS of the place (the people
    run to its bailey while a raid lasts), else None. The fort first by id, as war_engine._fort_in_county."""
    here = _xy(conn, sid)
    if not here or not county:
        return None
    for fid, fx, fy in tg._rows(conn, "MATCH (c:LocationNode {id: $c})-[:CONTAINS]->(f:LocationNode) "
                                      "WHERE f.type = 'Fortification' RETURN f.id, f.x, f.y ORDER BY f.id",
                                {"c": county}):
        if fx is None or fy is None:
            continue
        if math.hypot(float(fx) - here[0], float(fy) - here[1]) <= BAILEY_FLEE_UNITS:
            return fid
    return None


# ----------------------------------------------------------------------------------------
# ONE function for every raise of unrest by a burning (R15; PLAN_D T1 addendum)
# ----------------------------------------------------------------------------------------
def bump_unrest(conn, fin_state, county, settlement, delta):
    """Raise unrest by `delta` where `settlement` stands. TODAY unrest is the county's alone (finance state
    `unrest`, keyed by the Count title: castellans._bump_county_unrest); the migration / place-wealth epic
    re-points THIS function to the settlement, and nothing else changes. `settlement` is already passed for it."""
    if not delta or not isinstance(fin_state, dict) or not county:
        return 0
    from db import castellans
    castellans._bump_county_unrest(conn, fin_state, county, "", int(delta))
    return int(delta)


def _fin_load(conn):
    from db import finance_engine as fe
    return fe._load_state(conn)


def _fin_save(conn, state):
    from db import finance_engine as fe
    fe._save_state(conn, state)


# ----------------------------------------------------------------------------------------
# plots seen from outside a month
# ----------------------------------------------------------------------------------------
class _Plots:
    """A place's plots outside town_growth's month: the same `.houses`, `.state(h)`, `.set(h, state)` a _Town has,
    and `.flush()` to write the changes (town_plots.set_plot_states)."""

    def __init__(self, conn, sid, d_ord):
        self.conn, self.sid, self.d_ord = conn, sid, int(d_ord)
        self.houses = tg._house_slots(conn, sid)
        self.states = town_plots.get_plot_states(conn, sid)
        self.changes = {}

    def state(self, h):
        return self.changes.get(h["i"]) or self.states.get(h["i"]) or h["state"]

    def set(self, h, st):
        self.changes[h["i"]] = st

    def flush(self):
        if self.changes:
            town_plots.set_plot_states(self.conn, self.sid, self.changes, since=self.d_ord)
            self.changes = {}
            self.states = town_plots.get_plot_states(self.conn, self.sid)


def _roof_slots(conn, sid):
    """The big roofs of the place that stand raised and with a door, best first: [(rank, slot index, structure id,
    name)] - the church and its kin, the monastery, the poorhouse, the hall (BIG_ROOFS)."""
    from db import generate_on_demand as god
    layout = god.load_cached_layout(sid) or {}
    states = town_plots.get_plot_states(conn, sid)
    out = []
    for i, b in enumerate(layout.get("buildings") or []):
        nm = b.get("name")
        if nm not in BIG_ROOFS or not b.get("structure_id"):
            continue
        st = states.get(i) or town_layout.slot_state(b)
        if st in ("burnt", "fallen"):
            continue
        out.append((BIG_ROOFS.index(nm), i, str(b["structure_id"]), nm))
    return sorted(out)


# ----------------------------------------------------------------------------------------
# the order of refuge (PLAN_D V, approved by the user 11-14)
# ----------------------------------------------------------------------------------------
def _move_bailey(conn, cid, sid, bailey):
    """Bailey shelter is refuge for days, not castle service: the bed is let go, home_id stays the burnt
    place (as on the green), and only LOCATED_IN moves to the fort's bailey."""
    conn.execute("MATCH (c:Character {id: $c})-[r:SLEEPS_AT]->(:LocationNode) DELETE r", {"c": cid})
    conn.execute("MATCH (c:Character {id: $c}) SET c.home_id = $h", {"c": cid, "h": sid})
    conn.execute("MATCH (c:Character {id: $c})-[r:LOCATED_IN]->(:LocationNode) DELETE r", {"c": cid})
    conn.execute("MATCH (c:Character {id: $c}), (l:LocationNode {id: $l}) CREATE (c)-[:LOCATED_IN]->(l)",
                 {"c": cid, "l": bailey})


def _refuge(conn, sid, plots, fams, bailey=None):
    """Place each burnt-out household, in the user's order: [during a raid beside a castle: the bailey]; 1 close
    kin with a roof in the same place (they lodge there, crowded); 2 an empty house; 3 the big roofs (church,
    monastery, poorhouse, hall); 4 the green (they stay as registered unhoused: the camp).
    -> [{"fam": [cids], "kind": "bailey"|"kin"|"empty"|"roof"|"green", "where": structure/fort id or "",
    "label": the roof's name}]. The households' houses are already burnt: they stand on the place's node."""
    out = []
    if not fams:
        return out
    from db import outings
    allc = sorted({c for f in fams for c in f})
    res = tg._residents(conn, sid)
    home_of = {}
    for stid, cs in sorted(res.items()):
        for c in sorted(cs):
            home_of.setdefault(c, stid)
    kin_of = outings._close_kin(conn, allc)
    by_struct = {h["structure_id"]: h for h in plots.houses if h["structure_id"]}
    empties = sorted((h for h in plots.houses if h["structure_id"] and plots.state(h) == "empty"),
                     key=lambda h: (h["founded"], h["i"]))
    roofs = _roof_slots(conn, sid)
    big = ("Big House", "Large Farm House")
    rank = outings._KIND_RANK
    for fam in fams:
        if bailey:
            for c in fam:
                _move_bailey(conn, c, sid, bailey)
            tg._forget_unhoused(conn, sid, fam)
            out.append({"fam": list(fam), "kind": "bailey", "where": bailey, "label": "the castle's bailey"})
            continue
        cands = []                                                  # 1: close kin with a roof in the place
        for c in fam:
            for kin, kind in kin_of.get(c, {}).items():
                if kin in fam:
                    continue
                stid = home_of.get(kin)
                h = by_struct.get(stid) if stid else None
                if h is not None and plots.state(h) == "built":
                    cands.append((rank[kind], stid))
        if cands:
            stid = min(cands)[1]
            tg._seat(conn, stid, fam)
            tg._forget_unhoused(conn, sid, fam)
            out.append({"fam": list(fam), "kind": "kin", "where": stid, "label": "kin's house"})
            continue
        if empties:                                                 # 2: an empty house (as town_growth step C)
            pick = next((h for h in empties if h["name"] in big), None) if len(fam) >= 5 else None
            pick = pick or empties[0]
            empties.remove(pick)
            tg._seat(conn, pick["structure_id"], fam)
            plots.set(pick, "built")
            tg._forget_unhoused(conn, sid, fam)
            out.append({"fam": list(fam), "kind": "empty", "where": pick["structure_id"], "label": "an empty house"})
            continue
        if roofs:                                                   # 3: the big roofs
            _r, _i, stid, nm = roofs[0]
            for c in fam:
                tg._move(conn, c, stid)
            tg._forget_unhoused(conn, sid, fam)
            out.append({"fam": list(fam), "kind": "roof", "where": stid, "label": nm})
            continue
        out.append({"fam": list(fam), "kind": "green", "where": "", "label": "the green"})   # 4: the green
    return out


def _phrase(kind, label, raid_over=False):
    if kind == "bailey" and raid_over:
        return "sheltering in the castle's bailey"
    return {"bailey": "sheltering in the castle's bailey while the raiders are in the county",
            "kin": "lodging crowded with kin in the same place",
            "empty": "living in an empty house",
            "roof": f"sheltering under the roof of the {label}" if label else "sheltering under a big roof",
            "green": "camped on the green",
            "home": "back home in the rebuilt house"}.get(kind, "without a roof")


def note_refuge(conn, sid, cids, kind, where=""):
    """Record, on the burnt-out register, where souls now shelter (town_growth step C seating a family in an empty
    house). A soul with no record is left alone."""
    b = tg._blob(conn, sid)
    reg = dict(b.get(tg.BLOB_BURNT) or {})
    n = 0
    for c in cids:
        if c in reg and isinstance(reg[c], dict):
            reg[c] = dict(reg[c], refuge=kind, where=where)
            n += 1
    if n:
        b[tg.BLOB_BURNT] = reg
        tg._set_blob(conn, sid, b)
    return n


# ----------------------------------------------------------------------------------------
# the aftermath of a burning
# ----------------------------------------------------------------------------------------
def aftermath(conn, sid, plots, got, d_ord, cause, county, name, war_id="", by="", bailey=None):
    """What follows a burning that town_growth._burn_houses did (`got` is its result): the refuge of each burnt-out
    household, the register and rebuild records on the place's blob, a memory line for each soul, the letters to
    close kin who serve in a castle. `cause`: 'raid' | 'ravage'. `by`: the raiders' lord's name (a raid).
    -> {"placed": [..refuge dicts..], "letters": n, "souls": n}."""
    out = {"placed": [], "letters": 0, "souls": len(got["homeless"])}
    homeless = list(got["homeless"])
    fams = sorted(_households(got), key=lambda g: (-len(g), g[0]))      # a household seeks one roof, the largest first
    placed = _refuge(conn, sid, plots, fams, bailey=bailey) if fams else []
    if hasattr(plots, "flush") and not isinstance(plots, tg._Town):
        plots.flush()
    out["placed"] = placed
    where_of = {}
    for p in placed:
        for c in p["fam"]:
            where_of[c] = p
    # ---- the records on the place: the burnt-out register and one rebuild record per burnt plot
    b = tg._blob(conn, sid)
    reg = dict(b.get(tg.BLOB_BURNT) or {})
    for slot in got["slots"]:
        for c in got["by_slot"].get(slot["i"], []):
            p = where_of.get(c) or {"kind": "green", "where": ""}
            reg[c] = {"day": int(d_ord), "cause": cause, "by": by, "plot": int(slot["i"]), "refuge": p["kind"],
                      "where": p["where"], "war": war_id}
    rb = dict(b.get(tg.BLOB_REBUILD) or {})
    for slot in got["slots"]:
        rb.setdefault(str(slot["i"]), new_entry(d_ord, got["by_slot"].get(slot["i"], [])))
    if isinstance(plots, tg._Town):                             # same-day NPC grant lands before letters are drafted
        _npc_grant(conn, plots.econ_st, plots.cid, rb, d_ord)
    for c in sorted(reg):                                       # old, housed records are let go
        rec = reg[c]
        if isinstance(rec, dict) and rec.get("refuge") in ("home", "empty") \
                and int(d_ord) - int(rec.get("day") or 0) > BURNT_KEEP_DAYS:
            reg.pop(c, None)
    bailey_cids = sorted(c for c, rec in reg.items()
                         if isinstance(rec, dict) and rec.get("refuge") == "bailey")
    if bailey_cids:
        alive_b = {r[0] for r in tg._rows(
            conn, "MATCH (c:Character) WHERE c.id IN $ids AND coalesce(c.is_dead, false) = false RETURN c.id",
            {"ids": bailey_cids})}
        for c in bailey_cids:
            if c not in alive_b:
                reg.pop(c, None)
    b[tg.BLOB_BURNT] = reg
    b[tg.BLOB_REBUILD] = rb
    tg._set_blob(conn, sid, b)
    # ---- a memory line for each burnt-out soul (plain facts, as every event memory is)
    now = _stamp(conn, d_ord)
    cause_txt = (f"by raiders of {by}" if by else "by raiders") if cause == "raid" else "by a ravaging host"
    for c in sorted(where_of):
        p = where_of[c]
        try:
            from db import send_out
            send_out._write_memory(
                conn, c, f"{_name(conn, c)}'s house in {name} was burnt down {cause_txt}. The household is unhurt, "
                         f"{_phrase(p['kind'], p['label'])}.", now, "burnt", long_term=True, importance=7)
        except Exception as exc:
            print(f"[raid_burn] memory for {c} skipped: {exc}")
    # ---- the letters to kin who serve in a castle
    try:
        out["letters"] = _kin_letters(conn, sid, name, got, where_of, d_ord, cause, by, rb=rb, war_id=war_id)
    except Exception as exc:
        print(f"[raid_burn] kin letters skipped: {exc}")
    return out


# ----------------------------------------------------------------------------------------
# the letter to kin who serve in a castle (PLAN_D U5)
# ----------------------------------------------------------------------------------------
def _fort_tree_ids(conn, fort_id):
    tree = {fort_id}
    for (bid,) in tg._rows(conn, "MATCH (f:LocationNode {id: $fid})-[:CONTAINS]->(b:LocationNode) RETURN b.id",
                           {"fid": fort_id}):
        if bid:
            tree.add(bid)
    for (rid,) in tg._rows(conn, "MATCH (f:LocationNode {id: $fid})-[:CONTAINS]->(b:LocationNode)"
                                 "-[:CONTAINS]->(r:LocationNode) RETURN r.id", {"fid": fort_id}):
        if rid:
            tree.add(rid)
    return tree


def _castle_servants(conn, kin_ids):
    """{kin id: fort id} of those of `kin_ids` who are living residents of a fort household and serve there:
    the officers and titled roles `fort_household_roles` returns PLUS every ordinary household or garrison
    servant (`outings.OUTING_SERVANT_KEYS | household_generator.SERVANT_AUTO_REFILL_ROLES`). Someone who left
    service, died, is imprisoned, is a refugee in the bailey, or is a ruler/the lord himself is absent."""
    from db import household_generator as hg
    from db import household_roles as hr
    from db import lieges, outings
    pid = _player_id(conn)
    cands = {}
    for k in sorted(set(kin_ids)):
        if not k or k == pid:
            continue
        f = hr.fort_of(conn, k)
        if f:
            cands[k] = f
    if not cands:
        return {}
    ids = sorted(cands)
    cmap = hr._char_map(conn, ids)
    rulers = lieges.rulers_among(conn, ids)
    held = {r[0] for r in tg._rows(
        conn, "MATCH (c:Character)-[:PRISONER_OF]->(:TitleNode) WHERE c.id IN $ids RETURN DISTINCT c.id",
        {"ids": ids})}
    homes = {r[0]: (r[1] or "") for r in tg._rows(
        conn, "MATCH (c:Character) WHERE c.id IN $ids RETURN c.id, coalesce(c.home_id, '')",
        {"ids": ids})}
    servant_keys = outings.OUTING_SERVANT_KEYS | hg.SERVANT_AUTO_REFILL_ROLES
    fort_info = {}
    out = {}
    for k in ids:
        ch = cmap.get(k)
        if not ch or ch["dead"] or "Player" in ch["roles"] or k in rulers or k in held:
            continue
        f = cands[k]
        if f not in fort_info:
            fort_info[f] = (
                _fort_tree_ids(conn, f),
                {r["cid"] for r in hr.fort_household_roles(conn, f)},
                hr._fort_resident_ids(conn, f),
                hr.lord_of_keep(conn, f),
            )
        tree, titled, res, lord = fort_info[f]
        hm = homes.get(k, "")
        in_house = (hm in tree) or (not hm and k in res) or bool(lord and ch["council_of"] == lord)
        if not in_house:
            continue
        if k in titled or (not ch["is_noble"] and hg.role_key_of(ch["roles"]) in servant_keys):
            out[k] = f
    return out


def _timber_fact(rec):
    if not isinstance(rec, dict):
        return NO_TIMBER_FACT
    have = float(rec.get("have") or 0.0)
    if rec.get("ruling") == "granted" or have >= float(rec.get("need") or HOUSE_TIMBER) - 1e-9:
        return TIMBER_GRANTED_FACT
    if have > 0.0:
        return "The house is to be rebuilt."
    return NO_TIMBER_FACT


def _with_timber_fact(facts, rec):
    tf = _timber_fact(rec)
    old = (NO_TIMBER_FACT, TIMBER_GRANTED_FACT, HOUSE_REBUILT_FACT, "The house is to be rebuilt.")
    out = [tf if f in old else f for f in (facts or [])]
    if tf not in out:
        out.append(tf)
    return out


def _sync_letter_timber(conn, sid, reg):
    """When timber is granted before a burnt-out letter is drafted (or sent), refresh its rebuild fact so the
    drafter never says the household has no timber after timber was granted."""
    from db import post_engine as pe
    for lt in pe.all_letters(conn):
        mark = lt.get("burnt_out")
        if not isinstance(mark, dict) or mark.get("place") != sid:
            continue
        plot = mark.get("plot")
        if plot is None or str(plot) not in reg:
            continue
        rec = reg[str(plot)]
        changed = False
        if lt.get("draft") and not lt.get("body"):
            nf = _with_timber_fact(lt["draft"].get("facts"), rec)
            if nf != lt["draft"].get("facts"):
                lt["draft"] = dict(lt["draft"], facts=nf)
                changed = True
        if isinstance(mark.get("facts"), list) and not mark.get("received"):
            nf = _with_timber_fact(mark["facts"], rec)
            if nf != mark["facts"]:
                lt["burnt_out"] = dict(mark, facts=nf)
                changed = True
        if changed:
            pe.save_letter(conn, lt)
    b = tg._blob(conn, sid)
    due = b.get(tg.BLOB_LETTERS)
    if due:
        upd, dirty = [], False
        for e in due:
            p = e.get("plot")
            if p is not None and str(p) in reg:
                nf = _with_timber_fact(e.get("facts"), reg[str(p)])
                if nf != e.get("facts"):
                    e = dict(e, facts=nf)
                    dirty = True
            upd.append(e)
        if dirty:
            b[tg.BLOB_LETTERS] = upd
            tg._set_blob(conn, sid, b)


def _burnt_letter_keys(conn):
    """Every burnt-out letter key (`burnt|{sid}|{d_ord}|{srv}`) already minted in the post."""
    from db import post_engine as pe
    keys = set()
    for lt in pe.all_letters(conn):
        ev = lt.get("drama_ev")
        if ev:
            keys.add(ev)
        mark = lt.get("burnt_out")
        if isinstance(mark, dict) and mark.get("key"):
            keys.add(mark["key"])
    return keys


def _burn_day_of_key(key, fallback):
    parts = str(key or "").split("|")
    if len(parts) >= 4 and parts[0] == "burnt":
        try:
            return int(parts[2])
        except ValueError:
            pass
    return int(fallback)


def _dedupe_pending(entries, skip_keys=()):
    by_key = {}
    order = []
    no_key = []
    for e in entries or []:
        if not isinstance(e, dict):
            continue
        k = e.get("key") or ""
        if not k:
            no_key.append(e)
            continue
        if k in skip_keys:
            continue
        if k not in by_key:
            order.append(k)
        by_key[k] = e
    return [by_key[k] for k in order] + no_key


def _kin_letters(conn, sid, name, got, where_of, d_ord, cause, by, rb=None, war_id=""):
    """One letter to each castle servant with kin among the burnt-out: from the kin who is closest to the servant
    (spouse, child, parent, sibling), her facts only - the model writes the words (post_engine.create_letter,
    draft purpose kin_home: the writer's own news of home). The letter rides the real post; the servant learns of it
    on delivery (on_letter_received). -> the number of letters minted now (the rest wait on the place)."""
    from db import outings, drama_engine as de
    homeless = list(got["homeless"])
    if not homeless:
        return 0
    kin_of = outings._close_kin(conn, homeless)
    every = sorted({k for ks in kin_of.values() for k in ks} - set(homeless))
    if not every:
        return 0
    servants = _castle_servants(conn, every)
    if not servants:
        return 0
    if rb is None:
        rb = dict(tg._blob(conn, sid).get(tg.BLOB_REBUILD) or {})
    plot_of = {}
    for slot in got["slots"]:
        for c in got["by_slot"].get(slot["i"], []):
            plot_of[c] = int(slot["i"])
    sent_keys = _burnt_letter_keys(conn)
    rank = outings._KIND_RANK
    sent = 0
    pending = []
    for srv in sorted(servants):
        key = f"burnt|{sid}|{int(d_ord)}|{srv}"
        if key in sent_keys:
            continue
        rel = sorted(((rank[kind], c) for c in homeless for k, kind in kin_of.get(c, {}).items() if k == srv))
        if not rel:
            continue
        writer = rel[0][1]
        plot_i = plot_of.get(writer)
        rec = rb.get(str(plot_i)) if plot_i is not None else None
        kin_names = sorted({_name(conn, c) for _r, c in rel})
        p = where_of.get(writer) or {"kind": "green", "label": "the green"}
        cause_txt = (f"burnt down when raiders of {by} came" if by else "burnt down when raiders came") \
            if cause == "raid" else "burnt down when a host ravaged the county"
        facts = [de._kin_bond_fact(conn, writer, srv),
                 f"The writer's house in {name} was {cause_txt}.",
                 f"Nobody of the household was hurt: {', '.join(kin_names)}.",
                 f"The household is now {_phrase(p['kind'], p['label'])}.",
                 _timber_fact(rec)]
        if _mint_letter(conn, srv, writer, facts, key, sid, d_ord=d_ord, plot=plot_i):
            sent_keys.add(key)
            sent += 1
        else:
            pending.append({"servant": srv, "sender": writer, "facts": facts, "key": key, "day": int(d_ord),
                            "plot": plot_i, "cause": cause, "by": by, "name": name, "war": war_id})
    if pending:
        b = tg._blob(conn, sid)
        b[tg.BLOB_LETTERS] = _dedupe_pending(list(b.get(tg.BLOB_LETTERS) or []) + pending, skip_keys=sent_keys)
        tg._set_blob(conn, sid, b)
    return sent


def _mint_letter(conn, servant, writer, facts, key, sid, d_ord=None, plot=None):
    """The one mint: a drafted soul-voiced letter (post_engine.create_letter) from the writer to the servant, marked
    on its blob so its delivery can be told (on_letter_received). Sent from `sid` (the burnt place, never the bailey),
    stamped on `d_ord`, and minted with `origin='instrument'` (the post's uncapped soul-voiced / kin-news lane).
    Never mints twice for one `key`. -> letter id or None."""
    from db import post_engine as pe
    if key and key in _burnt_letter_keys(conn):
        return None
    stamp_ord = _burn_day_of_key(key, tg._today(conn)) if d_ord is None else int(d_ord)
    lid = pe.create_letter(conn, writer, servant, "", intent="news", signed=True, origin="instrument",
                           drama_ev=key, sent_minute=_stamp(conn, stamp_ord),
                           draft={"purpose": "kin_home", "facts": list(facts), "deliver": ""}, from_place=sid)
    if not lid:
        return None
    lt = pe.load_letter(conn, lid)
    if lt is not None:
        mark = {"place": sid, "key": key, "facts": list(facts)}
        if plot is not None:
            mark["plot"] = int(plot)
        lt["burnt_out"] = mark
        pe.save_letter(conn, lt)
    return lid


def _retry_facts(conn, sid, e, b, d_ord=None):
    """Rebuild a deferred kin letter's facts at the retry day from the current burnt-out register and rebuild record
    (where the household now shelters, whether timber was granted or the house rebuilt, whether the raid is over),
    never from the frozen facts of the fire day."""
    from db import outings, drama_engine as de
    writer, srv = e["sender"], e["servant"]
    burnt_reg = b.get(tg.BLOB_BURNT) or {}
    rb = b.get(tg.BLOB_REBUILD) or {}
    wrec = burnt_reg.get(writer) if isinstance(burnt_reg.get(writer), dict) else {}
    pname = e.get("name") or _loc_name(conn, sid) or "home"
    if e.get("plot") is not None:
        plot_i = int(e["plot"])
    elif wrec.get("plot") is not None:
        plot_i = int(wrec["plot"])
    else:
        plot_i = next((int(k) for k, v in sorted(rb.items(), key=lambda kv: int(kv[0]))
                       if writer in (v.get("fam") or [])), None)
    rec = rb.get(str(plot_i)) if plot_i is not None else None
    cause = wrec.get("cause") or e.get("cause") or (
        "ravage" if any("ravaged the county" in str(f) for f in (e.get("facts") or [])) else "raid")
    by = wrec.get("by") if "by" in wrec else (e.get("by") or "")
    war_id = wrec.get("war") or e.get("war") or ""
    hrow = _one(conn, "MATCH (c:Character {id: $c}) RETURN coalesce(c.home_id, '')", {"c": writer})
    cur_home = str(hrow[0] or "") if hrow else ""
    lrow = _one(conn, "MATCH (c:Character {id: $c})-[:LOCATED_IN]->(l:LocationNode) "
                      "RETURN l.id ORDER BY l.id LIMIT 1", {"c": writer})
    cur_loc = str(lrow[0] or "") if lrow else ""
    slot_h = next((h for h in tg._house_slots(conn, sid) if h["i"] == plot_i), None) if plot_i is not None else None
    pstates = town_plots.get_plot_states(conn, sid) if plot_i is not None else {}
    slot_state = (pstates.get(plot_i) or slot_h["state"]) if slot_h is not None else pstates.get(plot_i)
    slot_struct = slot_h["structure_id"] if slot_h is not None else ""
    reg_kind = wrec.get("refuge") or ""
    reg_where = wrec.get("where") or ""
    if reg_kind == "home" or (slot_struct and cur_home == slot_struct and slot_state == "built"):
        kind, label = "home", ""
    elif reg_kind == "bailey" and cur_loc == reg_where and reg_where:
        kind, label = "bailey", "the castle's bailey"
    elif reg_kind == "roof" and (not cur_home or cur_home == reg_where):
        kind, label = "roof", _loc_name(conn, reg_where)
    elif reg_kind in ("kin", "empty") and cur_home and cur_home != sid:
        kind, label = reg_kind, ("kin's house" if reg_kind == "kin" else "an empty house")
    elif cur_home and cur_home != sid:
        sname = _loc_name(conn, cur_home)
        if sname in BIG_ROOFS:
            kind, label = "roof", sname
        elif rec is None and slot_state == "built":
            kind, label = "home", ""
        else:
            kind, label = "kin", "kin's house"
    else:
        kind, label = "green", "the green"
    rb_over = False
    if cause == "raid" and war_id:
        rb_rec = (_fin_load(conn).get("raid_burn") or {}).get(war_id)
        if isinstance(rb_rec, dict) and rb_rec.get("over"):
            ov = rb_rec["over"]
            rb_over = True if ov is True or d_ord is None else int(ov) <= int(d_ord)
    wrow = _one(conn, "MATCH (w:WarNode {id: $id}) RETURN w.status, coalesce(w.ended_day, 0)",
                {"id": war_id}) if (cause == "raid" and war_id) else None
    if cause != "raid":
        raid_raging = False
    elif wrow is not None:
        raid_raging = not rb_over and (
            wrow[0] == "raging" or (d_ord is not None and int(wrow[1] or 0) > int(d_ord)))
    else:
        raid_raging = bool(war_id and not rb_over and kind == "bailey")
    rebuilt = (kind == "home") or (plot_i is not None and rec is None and slot_state not in (None, "burnt", "fallen"))
    fam_cids = set(rec.get("fam") or []) if isinstance(rec, dict) else set()
    if plot_i is not None:
        for cid_, rc_ in burnt_reg.items():
            if isinstance(rc_, dict) and rc_.get("plot") == plot_i:
                fam_cids.add(cid_)
    fam_cids.add(writer)
    alive_fam = sorted(r[0] for r in tg._rows(
        conn, "MATCH (c:Character) WHERE c.id IN $ids AND coalesce(c.is_dead, false) = false RETURN c.id",
        {"ids": sorted(fam_cids)}))
    kin_of = outings._close_kin(conn, alive_fam) if alive_fam else {}
    kin_cids = [c for c in alive_fam if srv in (kin_of.get(c) or {})] or [writer]
    kin_names = sorted({_name(conn, c) for c in kin_cids})
    cause_txt = (f"burnt down when raiders of {by} came" if by else "burnt down when raiders came") \
        if cause == "raid" else "burnt down when a host ravaged the county"
    facts = [de._kin_bond_fact(conn, writer, srv),
             f"The writer's house in {pname} was {cause_txt}."]
    if cause == "raid":
        facts.append(RAID_RAGING_FACT if raid_raging else RAID_OVER_FACT)
    facts.extend([
        f"Nobody of the household was hurt: {', '.join(kin_names)}.",
        f"The household is now {_phrase(kind, label, raid_over=(cause == 'raid' and not raid_raging))}.",
        HOUSE_REBUILT_FACT if rebuilt else _timber_fact(rec),
    ])
    return facts, plot_i


def retry_letters(conn, sid, d_ord):
    """The month's try at the letters the post could not take on the day: each once, dropped after LETTER_RETRY_DAYS
    or when its writer or reader is gone or left castle service, with facts rebuilt on the retry day from the current
    burnt-out register and rebuild record."""
    b = tg._blob(conn, sid)
    raw_due = list(b.get(tg.BLOB_LETTERS) or [])
    if not raw_due:
        return 0
    sent_keys = _burnt_letter_keys(conn)
    due = _dedupe_pending(raw_due, skip_keys=sent_keys)
    keep, sent = [], 0
    for e in due:
        key = e.get("key") or ""
        if key and key in sent_keys:
            continue
        burn_day = int(e.get("day") or _burn_day_of_key(key, d_ord))
        if int(d_ord) - burn_day > LETTER_RETRY_DAYS:
            continue
        alive = {r[0] for r in tg._rows(conn, "MATCH (c:Character) WHERE c.id IN $ids AND "
                                              "coalesce(c.is_dead, false) = false RETURN c.id",
                                        {"ids": [e["servant"], e["sender"]]})}
        if len(alive) < 2 or e["servant"] not in _castle_servants(conn, [e["servant"]]):
            continue
        facts, plot_i = _retry_facts(conn, sid, e, b, d_ord=d_ord)
        if _mint_letter(conn, e["servant"], e["sender"], facts, key, sid, d_ord=d_ord, plot=plot_i):
            if key:
                sent_keys.add(key)
            sent += 1
        else:
            keep.append(dict(e, facts=facts, plot=plot_i))
    b = tg._blob(conn, sid)
    keep = _dedupe_pending(keep, skip_keys=sent_keys)
    if keep:
        b[tg.BLOB_LETTERS] = keep
    else:
        b.pop(tg.BLOB_LETTERS, None)
    tg._set_blob(conn, sid, b)
    return sent


def on_letter_received(conn, letter, now_min):
    """post_engine._receive_memory's hook: a letter that carries `burnt_out` has reached the servant. She now KNOWS it
    (a long memory, plain facts) and carries sorrow (affect.feel; the daily budget caps it). Once per letter."""
    mark = (letter or {}).get("burnt_out")
    if not isinstance(mark, dict) or mark.get("received"):
        return False
    mark["received"] = True
    rcid, scid = letter.get("recipient_cid"), letter.get("sender_cid")
    sid = mark.get("place") or ""
    pname = _loc_name(conn, sid) if sid else ""
    rebuilt = HOUSE_REBUILT_FACT in (mark.get("facts") or [])
    tail = "was burnt down and the household is back home in the rebuilt house." if rebuilt \
        else "was burnt down and the household is homeless."
    try:
        from db import send_out
        send_out._write_memory(
            conn, rcid, f"A letter told {_name(conn, rcid)} that the house of {_name(conn, scid)} in {pname or 'home'}"
                        f" {tail}", now_min, "burnnews", long_term=True,
            importance=7)
    except Exception as exc:
        print(f"[raid_burn] servant memory skipped: {exc}")
    try:
        from db import affect
        moods = getattr(sys.modules.get("main"), "character_moods", None)
        affect.feel(conn, rcid, stress=BURN_NEWS_STRESS, mood="sad", moods=moods, now_min=now_min,
                    why="news of a burnt family house", tag="raid_burn")
    except Exception as exc:
        print(f"[raid_burn] servant sorrow skipped: {exc}")
    return True


# ----------------------------------------------------------------------------------------
# rebuilding (PLAN_D V)
# ----------------------------------------------------------------------------------------
def new_entry(d_ord, fam):
    """A burnt plot's rebuild record, opened the day it burnt: no labour yet, no timber of its own, the household
    that lived there (it comes home when the house stands again)."""
    return {"start": int(d_ord), "last": int(d_ord), "labour": 0.0, "need": HOUSE_TIMBER, "have": 0.0,
            "fam": sorted(fam), "ruling": ""}


def _accrue(e, d_ord):
    """Labour since the record's last day, at the pace its timber allows: the full pace given all its timber,
    UNTIMBERED_RATE of it with none, between in proportion."""
    dt = max(0, int(d_ord) - int(e.get("last") or e.get("start") or 0))
    need = float(e.get("need") or 0.0)
    share = 1.0 if need <= 0 else max(0.0, min(1.0, float(e.get("have") or 0.0) / need))
    rate = UNTIMBERED_RATE + (1.0 - UNTIMBERED_RATE) * share
    e["labour"] = round(float(e.get("labour") or 0.0) + dt * rate, 4)
    e["last"] = int(d_ord)


def pending_timber(conn, sid):
    """The plots waiting on the lord's word: [{"plot", "need", "have", "ruling", "souls"}] - burnt houses whose
    timber is not yet granted. What the steward lays before the lord (a later client reads it)."""
    b = tg._blob(conn, sid)
    out = []
    for k, e in sorted((b.get(tg.BLOB_REBUILD) or {}).items(), key=lambda kv: int(kv[0])):
        if float(e.get("have") or 0.0) < float(e.get("need") or 0.0):
            out.append({"plot": int(k), "need": e.get("need"), "have": e.get("have"),
                        "ruling": e.get("ruling") or "", "souls": len(e.get("fam") or [])})
    return out


def _timber_stock(econ_st, county):
    c = ((econ_st or {}).get("counties") or {}).get(county)
    return float(((c or {}).get("stock") or {}).get("timber_load", 0.0) or 0.0)


def _grant_into(econ_st, county, reg, d_ord, keys):
    """Move timber from the county's store onto each listed record, whole houses at a time, while the store holds
    it (econ.take - the store loses exactly what the records gain). -> (houses granted, timber moved)."""
    from db import econ
    n, moved = 0, 0.0
    for k in keys:
        e = reg[k]
        want = round(float(e.get("need") or 0.0) - float(e.get("have") or 0.0), 2)
        if want <= 0:
            continue
        if _timber_stock(econ_st, county) + 1e-9 < want:
            break
        took = econ.take(econ_st, county, "timber_load", want)
        if took <= 0:
            break
        _accrue(e, d_ord)                       # the labour done so far counts at the slower pace
        e["have"] = round(float(e.get("have") or 0.0) + took, 2)
        e["ruling"] = "granted"
        n += 1
        moved = round(moved + took, 2)
    return n, moved


def _npc_grant(conn, econ_st, county, reg, d_ord):
    """An NPC lord grants timber from his county's store while it holds whole houses."""
    waiting = [k for k in sorted(reg, key=int) if not reg[k].get("ruling")
               and float(reg[k].get("have") or 0.0) < float(reg[k].get("need") or 0.0)]
    if waiting and tg._county_has_record(econ_st, county) \
            and _county_lord(conn, county) not in (None, _player_id(conn)):
        n, _moved = _grant_into(econ_st, county, reg, d_ord, waiting)
        return n
    return 0


def grant_timber(conn, pid, sid, plot=None):
    """THE LORD'S DECISION, server door of a later chip (the reeve or the steward lays it before him): grant timber
    from his county's stores to the burnt houses of place `sid` - one `plot` (a layout slot index) or all that
    wait. Real timber, moved: the county's `timber_load` store loses what the houses' records gain. Whole houses,
    while the store holds it. Asked twice: nothing more is granted. Always returns a dict; failures ride ok/reason.
    -> {"ok", "reason"?, "houses", "timber"}."""
    with town_plots._guard():
        b = tg._blob(conn, sid)
        if not town_layout.is_v2(b):
            return {"ok": False, "reason": "no_plots", "houses": 0, "timber": 0.0}
        county = _county_of_place(conn, sid)
        if not county or not pid or _county_lord(conn, county) != pid:
            return {"ok": False, "reason": "not_yours", "houses": 0, "timber": 0.0}
        reg = dict(b.get(tg.BLOB_REBUILD) or {})
        keys = [k for k in sorted(reg, key=int)
                if (plot is None or int(k) == int(plot))
                and float(reg[k].get("have") or 0.0) < float(reg[k].get("need") or 0.0)]
        if not keys:
            return {"ok": False, "reason": "nothing_to_grant", "houses": 0, "timber": 0.0}
        from db import econ
        st = econ.load(conn)
        d_ord = tg._today(conn)
        n, moved = _grant_into(st, county, reg, d_ord, keys)
        if n <= 0:
            return {"ok": False, "reason": "short_timber", "houses": 0, "timber": 0.0}
        econ.save(conn, st)
        b = tg._blob(conn, sid)
        cur = dict(b.get(tg.BLOB_REBUILD) or {})
        for k in keys:
            if k in reg:
                cur[k] = reg[k]
        b[tg.BLOB_REBUILD] = cur
        tg._set_blob(conn, sid, b)
        _sync_letter_timber(conn, sid, cur)
        return {"ok": True, "houses": n, "timber": moved}


def refuse_timber(conn, pid, sid, plot=None):
    """The lord refuses the timber: the houses stay on their own slow pace and the county's unrest reflects it, once
    per house refused (through bump_unrest). A house he refused may be granted later. -> {"ok", "reason"?,
    "houses"}."""
    with town_plots._guard():
        b = tg._blob(conn, sid)
        if not town_layout.is_v2(b):
            return {"ok": False, "reason": "no_plots", "houses": 0}
        county = _county_of_place(conn, sid)
        if not county or not pid or _county_lord(conn, county) != pid:
            return {"ok": False, "reason": "not_yours", "houses": 0}
        reg = dict(b.get(tg.BLOB_REBUILD) or {})
        keys = [k for k in sorted(reg, key=int)
                if (plot is None or int(k) == int(plot)) and reg[k].get("ruling") != "refused"
                and float(reg[k].get("have") or 0.0) < float(reg[k].get("need") or 0.0)]
        if not keys:
            return {"ok": False, "reason": "nothing_to_refuse", "houses": 0}
        b = tg._blob(conn, sid)
        cur = dict(b.get(tg.BLOB_REBUILD) or {})
        for k in keys:
            if k in cur:
                cur[k] = dict(cur[k], ruling="refused")
        b[tg.BLOB_REBUILD] = cur
        tg._set_blob(conn, sid, b)
        fin = _fin_load(conn)
        bump_unrest(conn, fin, county, sid, REFUSE_UNREST * len(keys))
        _fin_save(conn, fin)
        return {"ok": True, "houses": len(keys)}


def rebuild_step(conn, town, d_ord):
    """town_growth's month, for one place (`town` is its _Town): open a record for any burnt plot that lacks one (a
    ruin from before this package), let an NPC lord grant what his store allows, add the labour of the days since
    the last pass, and raise each house that has its labour: its Structure unmarked or raised, its household home
    from the roof that sheltered it. Then the bailey's refugees of a ended raid go on, and the letters the post
    could not take are tried again."""
    sid = town.sid
    tb = getattr(town, "blob", None)
    if isinstance(tb, dict) and not tb.get(tg.BLOB_REBUILD) and not tb.get(tg.BLOB_BURNT) \
            and not tb.get(tg.BLOB_LETTERS) and not any(town.state(h) == "burnt" for h in town.houses):
        return
    b = tg._blob(conn, sid)
    reg = dict(b.get(tg.BLOB_REBUILD) or {})
    by_i = {h["i"]: h for h in town.houses}
    dirty = False
    for h in town.houses:                                       # a burnt plot with no record (an older burning)
        if town.state(h) == "burnt" and str(h["i"]) not in reg:
            since = int((town_plots.states_of_blob(b).get(h["i"]) or {}).get("since") or d_ord)
            reg[str(h["i"])] = new_entry(since, [])
            dirty = True
    for k in sorted(reg, key=int):                              # a record whose plot is no longer burnt is spent
        h = by_i.get(int(k))
        if h is None or town.state(h) != "burnt":
            reg.pop(k)
            dirty = True
    n_granted = _npc_grant(conn, town.econ_st, town.cid, reg, d_ord)
    dirty = dirty or n_granted > 0
    done = []
    for k in sorted(reg, key=int):
        _accrue(reg[k], d_ord)
        dirty = True
        if float(reg[k]["labour"]) >= REBUILD_LABOUR_DAYS:
            done.append(k)
    if dirty:
        b = tg._blob(conn, sid)
        b[tg.BLOB_REBUILD] = reg
        tg._set_blob(conn, sid, b)
    if n_granted > 0:
        _sync_letter_timber(conn, sid, reg)
    for k in done:
        try:
            _complete(conn, town, by_i[int(k)], reg[k], d_ord)
            b = tg._blob(conn, sid)
            rb = dict(b.get(tg.BLOB_REBUILD) or {})
            rb.pop(k, None)
            if rb:
                b[tg.BLOB_REBUILD] = rb
            else:
                b.pop(tg.BLOB_REBUILD, None)
            tg._set_blob(conn, sid, b)
        except Exception as exc:
            print(f"[raid_burn] {sid} plot {k} not rebuilt this month: {exc}")
    release_bailey(conn, sid, d_ord, town=town)
    retry_letters(conn, sid, d_ord)


def _complete(conn, town, h, e, d_ord):
    """The house stands again: the plot built (its Structure unmarked, or raised on a plot that never had one), and the
    household still sheltering in the place goes home to it. A household that took an empty house of its own keeps it
    (the rebuilt one is then an empty house, free for the next to need a roof); the dead and those who have gone are
    not seated."""
    town._build(h)
    fam = [c for c in e.get("fam") or []]
    reg = dict(tg._blob(conn, town.sid).get(tg.BLOB_BURNT) or {})
    here = {r[0] for r in tg._rows(conn, "MATCH (s:LocationNode {id: $sid})-[:CONTAINS]->(b:LocationNode) "
                                         "WHERE b.type = 'Structure' RETURN b.id ORDER BY b.id", {"sid": town.sid})}
    here.add(town.sid)
    for c in list(fam):
        rec = reg.get(c) if isinstance(reg.get(c), dict) else {}
        if rec.get("refuge") == "bailey" and rec.get("where"):
            here.add(rec["where"])
    rows = tg._rows(conn, "MATCH (c:Character) WHERE c.id IN $ids AND coalesce(c.is_dead, false) = false "
                          "AND NOT 'Player' IN c.roles RETURN c.id, coalesce(c.home_id, '')",
                    {"ids": sorted(fam)}) if fam else []
    movers = sorted(c for c, home in rows
                    if home in here and (reg.get(c) or {}).get("refuge") != "empty")
    if movers and h["structure_id"]:
        tg._seat(conn, h["structure_id"], movers)
        tg._forget_unhoused(conn, town.sid, movers)
        note_refuge(conn, town.sid, movers, "home", h["structure_id"])
        town.out["housed"] += len(movers)
    else:
        town.set(h, "empty")


# ----------------------------------------------------------------------------------------
# the bailey, while a raid lasts
# ----------------------------------------------------------------------------------------
def release_bailey(conn, sid, d_ord, town=None, only_war=None):
    """The refugees in the castle's bailey whose raid is over (their war no longer raging, or `only_war`: the war that
    has just ended) go on through the ordinary order of refuge: kin, an empty house, the big roofs, the green.
    Dead bailey rows are pruned from the burnt-out register even while a raid still rages."""
    b = tg._blob(conn, sid)
    reg = b.get(tg.BLOB_BURNT) or {}
    lodged = {c: r for c, r in reg.items() if isinstance(r, dict) and r.get("refuge") == "bailey"}
    if not lodged:
        return 0
    alive_lodged = {r[0] for r in tg._rows(
        conn, "MATCH (c:Character) WHERE c.id IN $ids AND coalesce(c.is_dead, false) = false RETURN c.id",
        {"ids": sorted(lodged)})}
    dead_lodged = sorted(set(lodged) - alive_lodged)
    if dead_lodged:
        b = tg._blob(conn, sid)
        reg = dict(b.get(tg.BLOB_BURNT) or {})
        for c in dead_lodged:
            reg.pop(c, None)
            lodged.pop(c, None)
        if reg:
            b[tg.BLOB_BURNT] = reg
        else:
            b.pop(tg.BLOB_BURNT, None)
        tg._set_blob(conn, sid, b)
    if not lodged:
        return 0
    wars = sorted({r.get("war") for r in lodged.values() if r.get("war")})
    raging = {r[0] for r in tg._rows(conn, "MATCH (w:WarNode) WHERE w.id IN $ids AND w.status = 'raging' "
                                           "RETURN w.id ORDER BY w.id", {"ids": wars})} if wars else set()
    if only_war:
        raging.discard(only_war)
    free = sorted(c for c, r in lodged.items() if not r.get("war") or r.get("war") not in raging)
    if not free:
        return 0
    plots = town if town is not None else _Plots(conn, sid, d_ord)
    for c in free:                                                    # they stand on the place's node again
        tg._move(conn, c, sid)
    tg.note_unhoused(conn, sid, free, d_ord)
    by_house = {}
    for c in free:                                                    # one household per burnt house
        by_house.setdefault(lodged[c].get("plot"), []).append(c)
    fams = sorted((sorted(g) for g in by_house.values()), key=lambda g: (-len(g), g[0]))
    placed = _refuge(conn, sid, plots, fams, bailey=None)
    if town is None:
        plots.flush()
    b = tg._blob(conn, sid)
    reg = dict(b.get(tg.BLOB_BURNT) or {})
    for p in placed:
        for c in p["fam"]:
            if isinstance(reg.get(c), dict):
                reg[c] = dict(reg[c], refuge=p["kind"], where=p["where"])
    b[tg.BLOB_BURNT] = reg
    tg._set_blob(conn, sid, b)
    return len(free)


def raid_over(conn, war_id, d_ord):
    """war_engine's hook when a raid ends: the bailey of every place the raid burnt lets its refugees go. Never raises."""
    try:
        fin = _fin_load(conn)
        raw = (fin.get("raid_burn") or {}).get(war_id)
        if isinstance(raw, dict) and not raw.get("over"):
            raw["over"] = int(d_ord) if d_ord else True
            _fin_save(conn, fin)
        rec = raw or {}
        n = 0
        for sid in rec.get("places") or []:
            n += release_bailey(conn, sid, d_ord, only_war=war_id)
        return n
    except Exception as exc:
        print(f"[raid_burn] raid over {war_id}: {exc}")
        return 0


# ----------------------------------------------------------------------------------------
# the raid
# ----------------------------------------------------------------------------------------
def raid_house_count(riders, defenders):
    """How many houses a raid burns: the raid's own strength against what stands to stop it. RAID_BURN_MAX times the
    riders' share of (riders + the county's defenders at hand), rounded, never under RAID_BURN_MIN nor over
    RAID_BURN_MAX; 0 for a raid with no riders. A handful, never a share of every place."""
    r = max(0, int(riders or 0))
    d = max(0, int(defenders or 0))
    if r <= 0:
        return 0
    share = r / float(r + d)
    return max(RAID_BURN_MIN, min(RAID_BURN_MAX, int(round(RAID_BURN_MAX * share))))


def raid_places(conn, county, origin_xy):
    """The v2 places of the raided county the raid may burn, in the order it reaches them: villages before towns,
    then nearest the raiders' side (`origin_xy`: where they came from; None: by id), then id. A walled town is
    not among them. [(sid, type, name, blob)]."""
    if not county:
        return []
    out = []
    seen = set()
    for sid, typ, name, raw, sx, sy in tg._rows(
            conn,
            "MATCH (c:LocationNode {id: $c})-[:CONTAINS]->(s:LocationNode) "
            "WHERE c.type = 'County' AND s.type IN ['Settlement', 'Village'] "
            "RETURN s.id, s.type, s.name, s.blob, s.x, s.y ORDER BY s.id",
            {"c": county}):
        if not sid or sid in seen:
            continue
        seen.add(sid)
        if not raw or '"layout_version"' not in raw:
            continue
        try:
            blob = json.loads(raw)
        except (TypeError, ValueError):
            continue
        if not isinstance(blob, dict) or not town_layout.is_v2(blob):
            continue
        if is_walled(blob, conn, sid, typ, name):
            continue
        xy = (float(sx), float(sy)) if (sx is not None and sy is not None) else None
        dist = math.hypot(xy[0] - origin_xy[0], xy[1] - origin_xy[1]) if (xy and origin_xy) else 0.0
        out.append(((0 if typ == "Village" else 1), round(dist, 4), sid, typ, name, blob))
    out.sort(key=lambda t: t[:3])
    return [(sid, typ, name, blob) for _a, _b, sid, typ, name, blob in out]


def _h01(key):
    import zlib
    return (zlib.crc32(str(key).encode()) % 100_000) / 100_000.0


def _damage_rural_work(conn, county, war_id, day_ord):
    """Damage up to 1 intact unfortified rural military/supply work in `county`'s
    LocationNode.blob['works']['built'] by -RAID_WORK_DAMAGE (clamped >= 0).
    Zero coin moved and zero unrest change; returns the damaged work key or None."""
    if not county or conn is None:
        return None
    from db import finance_works as fw
    wks = fw.works_of(fw._county_blob(conn, county))
    built = wks.get("built") or {}
    if not isinstance(built, dict) or not built:
        return None
    _cond = lambda d: 100 if (not isinstance(d, dict) or d.get("condition") is None) else int(d.get("condition"))
    intact = [k for k in RAID_WORK_KEYS if isinstance(built.get(k), dict) and _cond(built[k]) >= fw.EFFECT_INTACT_AT]
    pool = intact or [k for k in RAID_WORK_KEYS if isinstance(built.get(k), dict) and _cond(built[k]) > 0]
    if not pool:
        return None
    picked = min(pool, key=lambda k: (_h01(f"raid_work|{war_id}|{county}|{int(day_ord)}|{k}"), k))
    built[picked]["condition"] = max(0, _cond(built[picked]) - RAID_WORK_DAMAGE)
    fw._save_works(conn, county, wks)
    return picked


def burn_for_raid(conn, war, riders, defenders, county, day_ord, origin_loc="", by=""):
    """war_engine._raid_pass's hook, once per raid (a record on the finance state, keyed by the war): burn a handful of
    houses (raid_house_count) in the place(s) of the raided county nearest the raiders' side, give every burnt-out
    soul the order of refuge, a memory and (where kin serve in a castle) a letter, raise the county's unrest once,
    and leave the steward's account its line. -> {"burnt": n, "places": [{"sid", "name", "burnt"}]} or None when
    nothing burnt (a v1 county, walled towns, no houses): then nothing else changes either - not even unrest."""
    war_id = str(war.get("id") or "")
    fin = _fin_load(conn)
    box = fin.setdefault("raid_burn", {})
    if war_id in box:
        return None                                             # a raid burns once
    box[war_id] = {"day": int(day_ord), "places": [], "burnt": 0}
    n = raid_house_count(riders, defenders)
    out = {"burnt": 0, "places": []}
    if n > 0 and county:
        origin_xy = _xy(conn, origin_loc) if origin_loc else None
        left = n
        for sid, typ, name, blob in raid_places(conn, county, origin_xy):
            if left <= 0:
                break
            try:
                plots = _Plots(conn, sid, day_ord)
                if not plots.houses:
                    continue
                res = tg._residents(conn, sid) if any(h["structure_id"] for h in plots.houses) else {}
                got = tg._burn_houses(conn, sid, plots, res, left, day_ord, spare_player=True)
                if not got["slots"]:
                    continue
                plots.flush()
                left -= len(got["slots"])
                bailey = _castle_beside(conn, sid, county)
                aftermath(conn, sid, plots, got, day_ord, cause="raid", county=county, name=name, war_id=war_id,
                          by=by, bailey=bailey)
                out["burnt"] += len(got["slots"])
                out["places"].append({"sid": sid, "name": name, "burnt": len(got["slots"])})
                _news(fin, sid, conn, day_ord, len(got["slots"]))
            except Exception as exc:
                print(f"[raid_burn] {sid} not burnt: {exc}")
    if out["burnt"] > 0:
        first = out["places"][0]["sid"]
        bump_unrest(conn, fin, county, first, RAID_UNREST_BASE + RAID_UNREST_PER_HOUSE * out["burnt"])
        dmg = None
        try:
            dmg = _damage_rural_work(conn, county, war_id, day_ord)
        except Exception as exc:
            print(f"[raid_burn] work damage in {county} skipped: {exc}")
        if dmg:
            out["damaged_work"] = dmg
        rec_box = {"day": int(day_ord), "places": [p["sid"] for p in out["places"]], "burnt": out["burnt"]}
        if dmg:
            rec_box["damaged_work"] = dmg
        box[war_id] = rec_box
    _fin_save(conn, fin)
    return out if out["burnt"] > 0 else None


# ----------------------------------------------------------------------------------------
# the fall of a walled town before its castle (P11, R12/R13; PLAN_D P4): the existing ravaging, once, heavier
# ----------------------------------------------------------------------------------------
TOWN_FALL_HOUSES = {"storm": 4, "betrayal": 4, "works": 2, "hunger": 1}   # stormed burns most; starved opens
TOWN_FALL_UNREST_BASE = 4       # heavier than a raid's RAID_UNREST_BASE; + RAID_UNREST_PER_HOUSE a house
TOWN_FALL_LOOT_SHARE = 0.25     # of each good in the county's store, carried off to the taker's own county


def burn_for_town_fall(conn, war, town_id, county, day_ord, how, by="", bailey=None, to_county=""):
    """A walled town has fallen to the siege's town stage: burn TOWN_FALL_HOUSES[how] houses through the one burning
    function (from the edge, where it was stormed), the burnt-out flee to `bailey` (the castle the survivors fall back
    into) through aftermath, unrest rises once through bump_unrest, and TOWN_FALL_LOOT_SHARE of each good in the
    county's store is MOVED (econ.take then econ.give: nothing minted, nothing lost) to `to_county`. Once per town per
    war (a record on the war's raid_burn entry, so raid_over sends the bailey on at peace; the loot by an econ mark).
    -> {"burnt": n, "loot": {good: units}}. Never raises."""
    war_id = str(war.get("id") or "")
    out = {"burnt": 0, "loot": {}}
    try:
        fin = _fin_load(conn)
        rec = fin.setdefault("raid_burn", {}).setdefault(war_id, {"day": int(day_ord), "places": [], "burnt": 0})
        # P11 F6: the burning is once (a replay reads its count back); the loot below runs on its own econ mark,
        # so a crash between the finance save and the econ save still carries the loot off on the replay
        done = town_id in (rec.get("towns_fallen") or [])
        if done:
            out["burnt"] = int((rec.get("town_burnt") or {}).get(town_id) or 0)
        else:
            rec.setdefault("towns_fallen", []).append(town_id)
        _blob, _typ, name = town_plots._node(conn, town_id)
        plots = None if done else _Plots(conn, town_id, day_ord)
        n = TOWN_FALL_HOUSES.get(how, 1)
        if not done and plots.houses:
            res = tg._residents(conn, town_id) if any(h["structure_id"] for h in plots.houses) else {}
            got = tg._burn_houses(conn, town_id, plots, res, n, day_ord, spare_player=True)
            if got["slots"]:
                plots.flush()
                aftermath(conn, town_id, plots, got, day_ord, cause="ravage", county=county, name=name or town_id,
                          war_id=war_id, by=by, bailey=bailey)
                out["burnt"] = len(got["slots"])
                rec.setdefault("town_burnt", {})[town_id] = out["burnt"]
                if town_id not in rec["places"]:
                    rec["places"].append(town_id)
                rec["burnt"] = int(rec.get("burnt") or 0) + out["burnt"]
                _news(fin, town_id, conn, day_ord, out["burnt"])
        if not done:
            bump_unrest(conn, fin, county, town_id, TOWN_FALL_UNREST_BASE + RAID_UNREST_PER_HOUSE * out["burnt"])
            _fin_save(conn, fin)
        from db import econ
        st = econ.load(conn)
        mark = f"tfall|{war_id}|{town_id}"
        if county and to_county and to_county != county and st.get("seeded_day") \
                and mark not in st.setdefault("deed_marks", {}):
            st["deed_marks"][mark] = int(day_ord)
            for good in sorted(econ.county(st, county)["stock"]):
                have = float(econ.county(st, county)["stock"].get(good) or 0.0)
                got_n = econ.take(st, county, good, round(have * TOWN_FALL_LOOT_SHARE, 2))
                if got_n > 0:
                    econ.give(st, to_county, good, got_n)
                    out["loot"][good] = got_n
            econ.save(conn, st)
    except Exception as exc:
        print(f"[raid_burn] town fall of {town_id}: {exc}")
    return out


def _news(fin, sid, conn, d_ord, n):
    """The steward's account (town_growth.news_lines): this month's burnt count and the camp, on the place's record.
    Data, never a toast."""
    month = int(d_ord) // 30
    rec = fin.setdefault(tg.KEY, {}).setdefault("towns", {}).setdefault(sid, {})
    nw = dict(rec.get("news") or {})
    if int(nw.get("month") or -1) != month:
        nw = {"month": month, "burnt": 0, "fell": 0, "built": 0, "camp": 0}
    nw["burnt"] = int(nw.get("burnt") or 0) + int(n)
    nw["camp"] = len(tg.unhoused(conn, sid))
    rec["news"] = nw
