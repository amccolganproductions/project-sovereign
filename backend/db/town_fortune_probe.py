"""TOWN FORTUNE probe (package "A town's fortune", 2026-11-15; db/town_growth.py).

Modelled on town_growth_probe.py's world-copy fixture (never opens the live world). Stamps chosen
places of its COPY as v2 and checks every signal and invariant of the monthly town fortune:

  B1   FED: county food band (plenty/enough -> THRIVING "fed"; lean -> HOLDING "lean"; dearth and
       famine -> FAILING "hungry", and a FAILING base is never lifted by trade)
  B2   CONTENT: county unrest from fin_state["unrest"] keyed by Count TitleNode.id (not county
       LocationNode.id), banded by council_intel.unrest_band (quiet 0..49 -> THRIVING, grumbling
       50..69 -> HOLDING, thieving 70..84 -> FAILING, riot >=85 -> FAILING), plus post-riot tax
       flight fin_state["flight_until"][county_id] > day -> FAILING
  B3   MEANS: county folk purse (econ.prosperity < 1 -> FAILING "poor"; >= 1 with comforts met ->
       THRIVING "purse"+"comforts"; >= 1 with comforts unmet -> HOLDING "purse"+"no_comforts"),
       plus the raised-town commoners rule (0d placeholder commoners >= 4 pass; < 4 at 0d fail;
       >= 4 with mean purse >= 60d pass)
  B4   SAFE: ravaged_week within RAVAGE_QUIET_WEEKS (13) -> FAILING "ravaged" and week 14 recovers;
       County.blob["banditry"] >= BANDITRY_WARN_AT (40) -> FAILING "bandits" and 39 is safe;
       active siege WarNode -> FAILING "siege" and fallen/ended recovers; OCCUPIED_BY edge ->
       FAILING "siege" and removal recovers
  TR   TRADE lean (+1 step): market charter, fair charter, setting kings_road ("through"/"ends"),
       river (through or dist <= 5.0), sea coast (not lake, dist <= 6.0), home merchants, and an
       active port not blockaded each lift HOLDING -> THRIVING
  KN   KNOCKS (-1 step each, only for its span): refused_liberty counts up to 365 days and no
       longer counts at 366 days (and clears if granted); reeve_overruled drops one step for 365
       days, expires at 366 days, and ignores lord_names=True; burnt_quarter drops one step while
       living souls shelter in bailey/kin/roof/green and clears when rehoused (empty/home) or dead;
       blockade drops an active port's trade and adds -1 knock while sparing non-ports; two knocks
       stack THRIVING -> FAILING
  OLD  Absence of every new field gives today's result; prospering() (ok, strength) contract holds
       (0.0 FAILING, 1.0 HOLDING, 1..2 THRIVING); SETTLERS_MINT stays False
  ST   blob["fortune"] = {"state", "reasons", "day"} is written once per month (idempotent within
       the same month, updated next month), leaves every other blob key untouched, carries short
       identifier keys only (no prose), and is deterministic across identical runs
  SIB  Two v2 places of the SAME county with different charters get different fortunes in the same
       monthly pass (market town THRIVING vs unchartered sibling HOLDING)

Headless (NO_LLM), on a world COPY:
    backend\\.venv\\Scripts\\python.exe backend\\db\\run_probes.py --probe town_fortune_probe
"""
import copy
import datetime
import json
import os
import sys

_HERE = os.path.dirname(os.path.abspath(__file__))
_BACKEND = os.path.dirname(_HERE)
if _BACKEND not in sys.path:
    sys.path.insert(0, _BACKEND)

PASSED, FAILED = [], []


def check(name, cond, detail=""):
    (PASSED if cond else FAILED).append(name)
    print(("PASS " if cond else "FAIL ") + name + (f" - {detail}" if detail and not cond else ""))
    return bool(cond)


def note(msg):
    print("NOTE " + msg)


if not os.environ.get("SOVEREIGN_WORLD_DIR"):
    print("REFUSING to run: SOVEREIGN_WORLD_DIR unset - use run_probes.py "
          "(the live world must never be opened by a probe).")
    sys.exit(2)
os.environ.setdefault("SOVEREIGN_NO_LLM", "1")

import main  # noqa: E402  - boots the world copy exactly as uvicorn would
from db import probe_harness as ph  # noqa: E402
from db import econ  # noqa: E402
from db import econ_catalog as ec  # noqa: E402
from db import generate_on_demand as god  # noqa: E402
from db import raid_burn  # noqa: E402
from db import reeve_choosing  # noqa: E402
from db import sea_lanes  # noqa: E402
from db import settlement_setting as ss  # noqa: E402
from db import town_growth as tg  # noqa: E402
from db import town_liberties as tlib  # noqa: E402
from db import war_engine  # noqa: E402

conn = main.conn
war_engine.configure(conn)


def rows(q, p=None):
    return ph.rows(conn, q, p)


def blob_of(lid):
    r = rows("MATCH (s:LocationNode {id: $id}) RETURN s.blob", {"id": lid})
    return json.loads(r[0][0] or "{}") if r else {}


def set_blob(lid, b):
    conn.execute("MATCH (s:LocationNode {id: $id}) SET s.blob = $b", {"id": lid, "b": json.dumps(b)})


def drop_layout(sid):
    for suf in ("_layout.json", "_heightmap.bin", "_colormap.png"):
        try:
            os.remove(os.path.join(god.ASSETS_TIER3_DIR, sid + suf))
        except OSError:
            pass


TYPE = {}
NAME = {}
for _id, _t, _nm in rows("MATCH (l:LocationNode) RETURN l.id, l.type, l.name ORDER BY l.id"):
    TYPE[_id] = _t
    NAME[_id] = _nm or ""


def county_of(lid):
    r = rows("MATCH (c:LocationNode)-[:CONTAINS]->(x:LocationNode {id: $id}) WHERE c.type = 'County' "
             "RETURN c.id ORDER BY c.id LIMIT 1", {"id": lid})
    return r[0][0] if r else None


COUNT_TITLE = {}
for _cid, _tid in rows("MATCH (t:TitleNode)-[:CAPITAL_LOCATION]->(c:LocationNode) "
                       "WHERE t.tier = 'Count' AND c.type = 'County' "
                       "RETURN c.id, t.id ORDER BY c.id, t.id"):
    COUNT_TITLE.setdefault(_cid, _tid)


def stamp_v2(sid):
    """Stamp the COPY's place as layout v2 (as town_growth_probe does), its setting lifted."""
    b = blob_of(sid)
    st = dict(b.get("setting") or {})
    my_c = county_of(sid)
    roads = []
    for r in st.get("roads") or []:
        r = dict(r)
        tt = TYPE.get(r.get("to_id")) or ""
        r["to_type"] = tt
        r["is_seat_fort"] = bool(b.get("seat") and tt == "Fortification" and my_c
                                 and county_of(r["to_id"]) == my_c)
        roads.append(r)
    st["roads"] = roads
    rv = st.get("river")
    if isinstance(rv, dict):
        rv = dict(rv)
        rv["width_m"] = round(ss.river_width_m(rv.get("width") or 1.5), 1)
        st["river"] = rv
    st["v"] = 2
    st["seat"] = bool(b.get("seat"))
    b["setting"] = st
    b["layout_version"] = 2
    set_blob(sid, b)
    drop_layout(sid)
    god.ensure_layout_geometry(conn, sid)
    return b


# ===== the cast ===================================================================================
_all_places = rows("MATCH (s:LocationNode) WHERE s.type IN ['Settlement', 'Village'] "
                   "RETURN s.id, s.type, s.name, s.blob ORDER BY s.id")
_raised = {r[0] for r in rows("MATCH (s:LocationNode)-[:CONTAINS]->(b:LocationNode) "
                              "WHERE s.type IN ['Settlement', 'Village'] AND b.type = 'Structure' "
                              "RETURN DISTINCT s.id ORDER BY s.id")}

_villages = [
    {"id": sid, "type": typ, "name": nm or "", "county": county_of(sid), "blob": json.loads(raw or "{}")}
    for sid, typ, nm, raw in _all_places
    if typ == "Village" and sid not in _raised and county_of(sid) in COUNT_TITLE
]

# Pick two villages in distinct counties: V_MAIN (unraised) and V_RAISED (to be raised for MEANS)
_used_counties = set()
V_MAIN = None
V_RAISED = None
for v in _villages:
    if v["county"] in _used_counties:
        continue
    if V_MAIN is None:
        V_MAIN = v
        _used_counties.add(v["county"])
    elif V_RAISED is None:
        V_RAISED = v
        _used_counties.add(v["county"])
        break

# Pick a county with at least two unraised non-port places for the same-county sibling comparison
_initial_ports = set(sea_lanes.ports(conn) or ())
_by_county = {}
for sid, typ, nm, _raw in _all_places:
    cid = county_of(sid)
    if cid and cid in COUNT_TITLE and sid not in _raised and sid not in _initial_ports:
        _by_county.setdefault(cid, []).append((sid, typ, nm or ""))

SIB_COUNTY = None
SIB_A = SIB_B = None
for cid in sorted(_by_county):
    if cid in _used_counties:
        continue
    if len(_by_county[cid]) >= 2:
        SIB_COUNTY = cid
        SIB_A, SIB_B = _by_county[cid][0][0], _by_county[cid][1][0]
        _used_counties.add(cid)
        break
if SIB_COUNTY is None:
    for cid in sorted(_by_county):
        if len(_by_county[cid]) >= 2:
            SIB_COUNTY = cid
            SIB_A, SIB_B = _by_county[cid][0][0], _by_county[cid][1][0]
            break

# Pick or activate a sea port Settlement for port trade + blockade checks
_active_ports = sea_lanes.ports(conn)
PORT_SID = None
for psid in sorted(_active_ports):
    if county_of(psid) in COUNT_TITLE:
        PORT_SID = psid
        break
if PORT_SID is None:
    _pot = sea_lanes.potential_ports(conn)
    for psid in sorted(_pot):
        pcid = county_of(psid)
        if pcid in COUNT_TITLE:
            cb = blob_of(pcid)
            wks = dict(cb.get("works") or {})
            built = dict(wks.get("built") or {})
            built["harbour"] = {"level": 1, "condition": 100}
            wks["built"] = built
            cb["works"] = wks
            set_blob(pcid, cb)
            sea_lanes.invalidate(conn)
            PORT_SID = psid
            break

# An attacker/occupier Count title distinct from V_MAIN's county title
MAIN_SID = V_MAIN["id"] if V_MAIN else ""
MAIN_CID = V_MAIN["county"] if V_MAIN else ""
MAIN_TID = COUNT_TITLE.get(MAIN_CID, "")
OTHER_TID = next((tid for cid, tid in sorted(COUNT_TITLE.items()) if cid != MAIN_CID and tid != MAIN_TID), "")

# A Fortification in MAIN_CID (for target_loc siege resolution)
_fort_rows = rows("MATCH (c:LocationNode {id: $c})-[:CONTAINS]->(f:LocationNode) "
                  "WHERE f.type = 'Fortification' RETURN f.id ORDER BY f.id LIMIT 1",
                  {"c": MAIN_CID}) if MAIN_CID else []
MAIN_FORT = _fort_rows[0][0] if _fort_rows else ""

# A living non-Player Character for burnt_quarter sheltering tests
_char_rows = rows("MATCH (c:Character) WHERE coalesce(c.is_dead, false) = false "
                  "AND NOT 'Player' IN c.roles RETURN c.id ORDER BY c.id LIMIT 1")
ALIVE_CID = _char_rows[0][0] if _char_rows else ""

check("cast: main village, raised-test village, two-place county, count titles, and living character found",
      bool(V_MAIN and V_RAISED and SIB_A and SIB_B and MAIN_TID and OTHER_TID and ALIVE_CID),
      f"main={MAIN_SID} raised={V_RAISED and V_RAISED['id']} sib=({SIB_A},{SIB_B}) port={PORT_SID}")

for _sid in sorted({s for s in (MAIN_SID, V_RAISED and V_RAISED["id"], SIB_A, SIB_B, PORT_SID) if s}):
    stamp_v2(_sid)

# Clear any pre-existing active wars or OCCUPIED_BY edges on the copy so SAFE starts clean
conn.execute("MATCH (:TitleNode)-[o:OCCUPIED_BY]->(:TitleNode) DELETE o")
conn.execute("MATCH (w:WarNode) WHERE w.status IN ['herald', 'raging'] SET w.status = 'ended'")
reeve_choosing.save(conn, {})
tlib.reset_memo()

BASE_DAY = datetime.date(1067, 6, 1).toordinal()
_MONTH_SEQ = [0]


def next_day():
    """Return a fresh ordinal day in a new 30-day month so month_step always runs."""
    _MONTH_SEQ[0] += 1
    return BASE_DAY + 30 * _MONTH_SEQ[0]


def set_county_banditry(cid, val):
    cb = blob_of(cid)
    if val is None:
        cb.pop("banditry", None)
        cb.pop("banditry_x", None)
    else:
        cb["banditry"] = int(val)
        cb["banditry_x"] = float(val)
    set_blob(cid, cb)


def clean_place(sid, *, banditry=20, dealt_empty=True, keep_setting=False, extra_blob=None):
    """Reset `sid` and its county to a neutral baseline (no charters, no knocks, no trade setting)."""
    cid = county_of(sid)
    if cid:
        set_county_banditry(cid, banditry)
    b = blob_of(sid)
    if not keep_setting:
        st = dict(b.get("setting") or {})
        b["setting"] = {
            "v": 2,
            "roads": list(st.get("roads") or []),
            "kings_road": None,
            "river": None,
            "coast": None,
            "seat": False,
        }
    if dealt_empty:
        b["liberties"] = {}
    else:
        b.pop("liberties", None)
    had_plots = "plot_states" in b
    b.pop("liberties_refused", None)
    b.pop("plot_states", None)
    b.pop(tg.BLOB_UNHOUSED, None)
    b.pop(tg.BLOB_BURNT, None)
    b.pop(tg.BLOB_REBUILD, None)
    b.pop(tg.BLOB_LETTERS, None)
    b.pop(tg.BLOB_FORTUNE, None)
    if extra_blob:
        b.update(copy.deepcopy(extra_blob))
    set_blob(sid, b)
    if had_plots:
        drop_layout(sid)
        god.ensure_layout_geometry(conn, sid)
    tlib.reset_memo()


def make_econ(cid, *, band="enough", people=1000, folk_d=10000, rw=0, comforts=None,
              merchants=None, blockade=None):
    rec = {"band": band, "folk_people": int(people), "folk_d": int(folk_d), "ravaged_week": int(rw)}
    if comforts is True:
        rec["wm_hist"] = {g: 0xF for g in ec.COMFORT_GOODS}
    elif comforts is False:
        rec["wm_hist"] = {g: 0x0 for g in ec.COMFORT_GOODS}
    st = {"counties": {cid: rec}}
    if merchants is not None:
        st["merchants"] = merchants
    if blockade is not None:
        st["blockade"] = list(blockade)
    return st


def eval_fortune(sid, econ_st, fin_state=None, d_ord=None):
    """Run month_step for `sid` on `d_ord` and return (fortune_dict, prospering_tuple)."""
    d = next_day() if d_ord is None else int(d_ord)
    fin = {} if fin_state is None else fin_state
    tg.month_step(conn, econ_st, {}, fin, datetime.date.fromordinal(d), only={sid})
    b = blob_of(sid)
    f = b.get(tg.BLOB_FORTUNE)
    ctx = tg._month_context(conn, econ_st, d)
    t = tg._Town(conn, sid, TYPE[sid], NAME[sid], b, county_of(sid), econ_st, {}, d,
                 fin_state=fin, ctx=ctx)
    t.houses = tg._house_slots(conn, sid)
    t.raised = any(h["structure_id"] for h in t.houses)
    return f, t.prospering()


# ===== B1: FED (county food band & FAILING overrides trade) =======================================
print("\n-- B1: FED (county food band) --")
clean_place(MAIN_SID)
f_plenty, p_plenty = eval_fortune(MAIN_SID, make_econ(MAIN_CID, band="plenty"))
f_enough, p_enough = eval_fortune(MAIN_SID, make_econ(MAIN_CID, band="enough"))
f_lean, p_lean = eval_fortune(MAIN_SID, make_econ(MAIN_CID, band="lean"))
f_dearth, p_dearth = eval_fortune(MAIN_SID, make_econ(MAIN_CID, band="dearth"))
f_famine, p_famine = eval_fortune(MAIN_SID, make_econ(MAIN_CID, band="famine"))

check("B1 plenty and enough -> THRIVING with 'fed'",
      f_plenty["state"] == tg.FORTUNE_THRIVING and "fed" in f_plenty["reasons"]
      and f_enough["state"] == tg.FORTUNE_THRIVING and "fed" in f_enough["reasons"],
      f"{f_plenty} / {f_enough}")
check("B1 lean (with no trade) -> HOLDING with 'lean' and strength 1.0",
      f_lean["state"] == tg.FORTUNE_HOLDING and "lean" in f_lean["reasons"] and p_lean == (True, 1.0),
      f"{f_lean} {p_lean}")
check("B1 dearth and famine -> FAILING with 'hungry' and (False, 0.0)",
      f_dearth["state"] == tg.FORTUNE_FAILING and "hungry" in f_dearth["reasons"] and p_dearth == (False, 0.0)
      and f_famine["state"] == tg.FORTUNE_FAILING and "hungry" in f_famine["reasons"] and p_famine == (False, 0.0),
      f"{f_dearth} / {f_famine}")

# A FAILING base signal is NEVER lifted by trade
tlib.grant(conn, MAIN_SID, "market", BASE_DAY)
f_hungry_mkt, p_hungry_mkt = eval_fortune(MAIN_SID, make_econ(MAIN_CID, band="dearth"))
check("B1 FAILING base (dearth) stays FAILING even when market charter is held",
      f_hungry_mkt["state"] == tg.FORTUNE_FAILING and "market" in f_hungry_mkt["reasons"]
      and p_hungry_mkt == (False, 0.0),
      f"{f_hungry_mkt}")

# ===== B2: CONTENT (Count TitleNode unrest + post-riot flight_until) ==============================
print("\n-- B2: CONTENT (county unrest & riot tax flight) --")
clean_place(MAIN_SID)
f_u0, _ = eval_fortune(MAIN_SID, make_econ(MAIN_CID), fin_state={"unrest": {MAIN_TID: 0}})
f_u49, _ = eval_fortune(MAIN_SID, make_econ(MAIN_CID), fin_state={"unrest": {MAIN_TID: 49}})
f_u50, p_u50 = eval_fortune(MAIN_SID, make_econ(MAIN_CID), fin_state={"unrest": {MAIN_TID: 50}})
f_u69, _ = eval_fortune(MAIN_SID, make_econ(MAIN_CID), fin_state={"unrest": {MAIN_TID: 69}})
f_u70, p_u70 = eval_fortune(MAIN_SID, make_econ(MAIN_CID), fin_state={"unrest": {MAIN_TID: 70}})
f_u85, p_u85 = eval_fortune(MAIN_SID, make_econ(MAIN_CID), fin_state={"unrest": {MAIN_TID: 85}})
f_wrong_key, _ = eval_fortune(MAIN_SID, make_econ(MAIN_CID), fin_state={"unrest": {MAIN_CID: 95}})

check("B2 unrest 0..49 on Count TitleNode -> THRIVING with 'quiet'",
      f_u0["state"] == tg.FORTUNE_THRIVING and "quiet" in f_u0["reasons"]
      and f_u49["state"] == tg.FORTUNE_THRIVING and "quiet" in f_u49["reasons"],
      f"{f_u0} / {f_u49}")
check("B2 unrest 50..69 -> HOLDING with 'grumbling' and (True, 1.0)",
      f_u50["state"] == tg.FORTUNE_HOLDING and "grumbling" in f_u50["reasons"] and p_u50 == (True, 1.0)
      and f_u69["state"] == tg.FORTUNE_HOLDING and "grumbling" in f_u69["reasons"],
      f"{f_u50} / {f_u69}")
check("B2 unrest 70 (thieving) and 85 (riot) -> FAILING with 'thieving'/'riot' and (False, 0.0)",
      f_u70["state"] == tg.FORTUNE_FAILING and "thieving" in f_u70["reasons"] and p_u70 == (False, 0.0)
      and f_u85["state"] == tg.FORTUNE_FAILING and "riot" in f_u85["reasons"] and p_u85 == (False, 0.0),
      f"{f_u70} / {f_u85}")
check("B2 unrest keyed by county LocationNode.id (wrong key) is ignored; Count TitleNode.id is required",
      f_wrong_key["state"] == tg.FORTUNE_THRIVING and "quiet" in f_wrong_key["reasons"],
      f"{f_wrong_key}")

d_fl = next_day()
f_flight_on, p_flight_on = eval_fortune(
    MAIN_SID, make_econ(MAIN_CID), fin_state={"flight_until": {MAIN_CID: d_fl + 1}}, d_ord=d_fl
)
d_fl_end = next_day()
f_flight_done, _ = eval_fortune(
    MAIN_SID, make_econ(MAIN_CID), fin_state={"flight_until": {MAIN_CID: d_fl_end}}, d_ord=d_fl_end
)
check("B2 post-riot flight_until > day -> FAILING 'riot'; flight_until == day recovers to THRIVING",
      f_flight_on["state"] == tg.FORTUNE_FAILING and "riot" in f_flight_on["reasons"]
      and p_flight_on == (False, 0.0) and f_flight_done["state"] == tg.FORTUNE_THRIVING,
      f"active={f_flight_on} ended={f_flight_done}")

# ===== B3: MEANS (folk purse, wants_status comforts, and raised-town commoners rule) ==============
print("\n-- B3: MEANS (folk purse, comforts met, raised-town souls/purses) --")
clean_place(MAIN_SID)
f_poor, p_poor = eval_fortune(MAIN_SID, make_econ(MAIN_CID, people=1000, folk_d=0))
f_no_comf, p_no_comf = eval_fortune(MAIN_SID, make_econ(MAIN_CID, people=1000, folk_d=10000, comforts=False))
f_comf, p_comf = eval_fortune(MAIN_SID, make_econ(MAIN_CID, people=1000, folk_d=10000, comforts=True))
# Exactly COMFORTS_MET_MIN (2 of 3) met for 2 of 4 weeks (0b0011 == 3)
ec_two = make_econ(MAIN_CID, people=1000, folk_d=10000)
ec_two["counties"][MAIN_CID]["wm_hist"] = {
    ec.COMFORT_GOODS[0]: 0x3,
    ec.COMFORT_GOODS[1]: 0x3,
    ec.COMFORT_GOODS[2]: 0x0,
}
f_two_comf, _ = eval_fortune(MAIN_SID, ec_two)

check("B3 folk purse below reserve (folk_d=0) -> FAILING 'poor' and (False, 0.0)",
      f_poor["state"] == tg.FORTUNE_FAILING and "poor" in f_poor["reasons"] and p_poor == (False, 0.0),
      f"{f_poor}")
check("B3 folk purse >= reserve with comforts unmet -> HOLDING ('purse', 'no_comforts') and (True, 1.0)",
      f_no_comf["state"] == tg.FORTUNE_HOLDING
      and "purse" in f_no_comf["reasons"] and "no_comforts" in f_no_comf["reasons"]
      and p_no_comf == (True, 1.0),
      f"{f_no_comf} {p_no_comf}")
check("B3 folk purse >= reserve with comforts met (all 3, or 2 of 3 in 2/4 weeks) -> THRIVING ('purse', 'comforts')",
      f_comf["state"] == tg.FORTUNE_THRIVING and "comforts" in f_comf["reasons"] and p_comf[0] is True
      and f_two_comf["state"] == tg.FORTUNE_THRIVING and "comforts" in f_two_comf["reasons"],
      f"{f_comf} / {f_two_comf}")

# Raised-town commoners rule (placeholder townsfolk hold 0d)
R_SID = V_RAISED["id"]
R_CID = V_RAISED["county"]
clean_place(R_SID)
god.ensure_settlement_layout(conn, R_SID)
for _g, _c in tlib._purses(conn, R_SID):
    if _g:
        conn.execute("MATCH (c:Character {id: $c}) SET c.gold = 0", {"c": _c})
pr0 = tlib.prosperity(conn, R_SID)
f_r_souls, p_r_souls = eval_fortune(R_SID, make_econ(R_CID, people=1000, folk_d=10000))
check("B3 raised village with >= 4 living commoners at 0d placeholder purses passes MEANS",
      pr0["souls"] >= tlib.PROSPER_MIN_SOULS and not tlib.is_prosperous(pr0)
      and f_r_souls["state"] == tg.FORTUNE_THRIVING and p_r_souls[0] is True,
      f"pr={pr0} fortune={f_r_souls}")

# Mark all but 2 commoners dead: < PROSPER_MIN_SOULS (4) and 0d -> MEANS fails ("poor")
_r_purses = tlib._purses(conn, R_SID)
_r_cids = [cid for _g, cid in _r_purses]
_killed = _r_cids[2:]
for _c in _killed:
    conn.execute("MATCH (c:Character {id: $c}) SET c.is_dead = true", {"c": _c})
f_r_few, p_r_few = eval_fortune(R_SID, make_econ(R_CID, people=1000, folk_d=10000))
check("B3 raised village reduced below PROSPER_MIN_SOULS (2 souls at 0d) -> FAILING 'poor'",
      f_r_few["state"] == tg.FORTUNE_FAILING and "poor" in f_r_few["reasons"] and p_r_few == (False, 0.0),
      f"{f_r_few}")
# Restore 2 more souls (4 total) and give them PROSPER_MEAN_D (60d) -> passes by is_prosperous too
for _c in _killed[:2]:
    conn.execute("MATCH (c:Character {id: $c}) SET c.is_dead = false", {"c": _c})
for _c in _r_cids[:4]:
    conn.execute("MATCH (c:Character {id: $c}) SET c.gold = $g", {"c": _c, "g": tlib.PROSPER_MEAN_D + 10})
pr_rich = tlib.prosperity(conn, R_SID)
f_r_rich, _ = eval_fortune(R_SID, make_econ(R_CID, people=1000, folk_d=10000))
check("B3 raised village with 4 commoners holding >= 60d passes is_prosperous -> THRIVING",
      tlib.is_prosperous(pr_rich) and f_r_rich["state"] == tg.FORTUNE_THRIVING,
      f"pr={pr_rich} fortune={f_r_rich}")
for _c in _killed[2:]:
    conn.execute("MATCH (c:Character {id: $c}) SET c.is_dead = false", {"c": _c})

# ===== B4: SAFE (ravaged_week, road banditry, active siege, occupation) ===========================
print("\n-- B4: SAFE (ravaged_week, road banditry, siege, occupation) --")
clean_place(MAIN_SID)
# Advance to a week high enough that wk - 14 > 0
d_safe = BASE_DAY + 30 * (_MONTH_SEQ[0] + 10)
_MONTH_SEQ[0] += 10
wk_now = d_safe // 7
f_rav_in, p_rav_in = eval_fortune(
    MAIN_SID, make_econ(MAIN_CID, rw=wk_now - tg.RAVAGE_QUIET_WEEKS), d_ord=d_safe
)
d_safe2 = next_day()
wk_now2 = d_safe2 // 7
f_rav_out, _ = eval_fortune(
    MAIN_SID, make_econ(MAIN_CID, rw=wk_now2 - (tg.RAVAGE_QUIET_WEEKS + 1)), d_ord=d_safe2
)
check("B4 ravaged_week within 13 weeks -> FAILING 'ravaged'; 14 weeks ago recovers to THRIVING",
      f_rav_in["state"] == tg.FORTUNE_FAILING and "ravaged" in f_rav_in["reasons"]
      and p_rav_in == (False, 0.0) and f_rav_out["state"] == tg.FORTUNE_THRIVING,
      f"13w={f_rav_in} 14w={f_rav_out}")

# Road banditry threshold: BANDITRY_WARN_AT == finance_roads.LAWLESS_AT (40)
set_county_banditry(MAIN_CID, tg.BANDITRY_WARN_AT - 1)
f_b39, _ = eval_fortune(MAIN_SID, make_econ(MAIN_CID))
set_county_banditry(MAIN_CID, tg.BANDITRY_WARN_AT)
f_b40, p_b40 = eval_fortune(MAIN_SID, make_econ(MAIN_CID))
set_county_banditry(MAIN_CID, 20)
check("B4 County.blob['banditry'] == 39 is safe (THRIVING); >= 40 (LAWLESS_AT) -> FAILING 'bandits'",
      tg.BANDITRY_WARN_AT == 40 and f_b39["state"] == tg.FORTUNE_THRIVING
      and f_b40["state"] == tg.FORTUNE_FAILING and "bandits" in f_b40["reasons"]
      and p_b40 == (False, 0.0),
      f"39={f_b39} 40={f_b40}")

# Active siege on WarNode (all STRING columns explicitly non-NULL per Kuzu law 10)
d_sg = next_day()
_siege_detail = json.dumps({
    "siege": {
        "invest_day": d_sg - 5,
        "target_title": MAIN_TID,
        "target_loc": MAIN_FORT,
    }
})
conn.execute(
    "CREATE (:WarNode {id: 'war_fortune_probe_sg', cb: 'cb_conquest', attacker_title: $att, "
    "defender_title: $def, goal_title: $goal, claimant_cid: '', started_day: $sd, ended_day: 0, "
    "status: 'raging', outcome: '', score: 0, tier: 'county', holy: false, detail: $det, "
    "private: false})",
    {"att": OTHER_TID, "def": MAIN_TID, "goal": MAIN_TID, "sd": d_sg - 10, "det": _siege_detail},
)
f_sg_on, p_sg_on = eval_fortune(MAIN_SID, make_econ(MAIN_CID), d_ord=d_sg)
# Once fallen_day is set (and before any OCCUPIED_BY edge), active siege clears
_fallen_detail = json.dumps({
    "siege": {
        "invest_day": d_sg - 5,
        "fallen_day": d_sg,
        "target_title": MAIN_TID,
        "target_loc": MAIN_FORT,
    }
})
conn.execute("MATCH (w:WarNode {id: 'war_fortune_probe_sg'}) SET w.detail = $det", {"det": _fallen_detail})
f_sg_fallen, _ = eval_fortune(MAIN_SID, make_econ(MAIN_CID))
conn.execute("MATCH (w:WarNode {id: 'war_fortune_probe_sg'}) DELETE w")
check("B4 active WarNode siege -> FAILING 'siege'; fallen/cleared siege recovers",
      f_sg_on["state"] == tg.FORTUNE_FAILING and "siege" in f_sg_on["reasons"]
      and p_sg_on == (False, 0.0) and f_sg_fallen["state"] == tg.FORTUNE_THRIVING,
      f"siege={f_sg_on} after={f_sg_fallen}")

# Military occupation via OCCUPIED_BY edge
d_occ = next_day()
conn.execute(
    "MATCH (g:TitleNode {id: $gt}), (a:TitleNode {id: $at}) "
    "CREATE (g)-[:OCCUPIED_BY {war_id: 'war_fortune_probe_occ', since_day: $d}]->(a)",
    {"gt": MAIN_TID, "at": OTHER_TID, "d": d_occ - 3},
)
f_occ_on, p_occ_on = eval_fortune(MAIN_SID, make_econ(MAIN_CID), d_ord=d_occ)
conn.execute(
    "MATCH (g:TitleNode {id: $gt})-[o:OCCUPIED_BY]->(a:TitleNode {id: $at}) DELETE o",
    {"gt": MAIN_TID, "at": OTHER_TID},
)
f_occ_off, _ = eval_fortune(MAIN_SID, make_econ(MAIN_CID))
check("B4 OCCUPIED_BY edge on county title -> FAILING 'siege'; directed DELETE recovers",
      f_occ_on["state"] == tg.FORTUNE_FAILING and "siege" in f_occ_on["reasons"]
      and p_occ_on == (False, 0.0) and f_occ_off["state"] == tg.FORTUNE_THRIVING,
      f"occ={f_occ_on} cleared={f_occ_off}")

# ===== TR: TRADE lean lifts HOLDING -> THRIVING ===================================================
print("\n-- TR: TRADE signals lift HOLDING -> THRIVING --")
clean_place(MAIN_SID)
f_hold0, p_hold0 = eval_fortune(MAIN_SID, make_econ(MAIN_CID, band="lean", folk_d=10000))
check("TR baseline lean county with no trade is HOLDING (True, 1.0)",
      f_hold0["state"] == tg.FORTUNE_HOLDING and p_hold0 == (True, 1.0), f"{f_hold0}")

# 1. Market charter
clean_place(MAIN_SID)
tlib.grant(conn, MAIN_SID, "market", BASE_DAY)
f_tr_mkt, p_tr_mkt = eval_fortune(MAIN_SID, make_econ(MAIN_CID, band="lean", folk_d=10000))
check("TR market charter lifts HOLDING -> THRIVING ('market') with purse strength > 1.0",
      f_tr_mkt["state"] == tg.FORTUNE_THRIVING and "market" in f_tr_mkt["reasons"]
      and p_tr_mkt[0] is True and p_tr_mkt[1] > 1.0,
      f"{f_tr_mkt} {p_tr_mkt}")

# 2. Fair charter
clean_place(MAIN_SID)
tlib.grant(conn, MAIN_SID, "fair", BASE_DAY)
f_tr_fair, _ = eval_fortune(MAIN_SID, make_econ(MAIN_CID, band="lean", folk_d=10000))
check("TR fair charter lifts HOLDING -> THRIVING ('fair')",
      f_tr_fair["state"] == tg.FORTUNE_THRIVING and "fair" in f_tr_fair["reasons"],
      f"{f_tr_fair}")

# 3. King's road ("through" and "ends")
for _kr in ("through", "ends"):
    clean_place(MAIN_SID)
    b = blob_of(MAIN_SID)
    b["setting"]["kings_road"] = _kr
    set_blob(MAIN_SID, b)
    f_kr, _ = eval_fortune(MAIN_SID, make_econ(MAIN_CID, band="lean", folk_d=10000))
    check(f"TR setting.kings_road='{_kr}' lifts HOLDING -> THRIVING ('trade_road')",
          f_kr["state"] == tg.FORTUNE_THRIVING and "trade_road" in f_kr["reasons"],
          f"{f_kr}")

# 4. River (through=True or dist <= 5.0 lifts; dist > 5.0 with through=False does not)
clean_place(MAIN_SID)
b = blob_of(MAIN_SID)
b["setting"]["river"] = {"through": False, "dist": 4.5, "width": 2.0}
set_blob(MAIN_SID, b)
f_rv_near, _ = eval_fortune(MAIN_SID, make_econ(MAIN_CID, band="lean", folk_d=10000))

clean_place(MAIN_SID)
b = blob_of(MAIN_SID)
b["setting"]["river"] = {"through": False, "dist": 9.0, "width": 2.0}
set_blob(MAIN_SID, b)
f_rv_far, _ = eval_fortune(MAIN_SID, make_econ(MAIN_CID, band="lean", folk_d=10000))
check("TR river within HAS_RIVER_DIST (5.0) lifts HOLDING -> THRIVING ('river'); far river stays HOLDING",
      f_rv_near["state"] == tg.FORTUNE_THRIVING and "river" in f_rv_near["reasons"]
      and f_rv_far["state"] == tg.FORTUNE_HOLDING and "river" not in f_rv_far["reasons"],
      f"near={f_rv_near} far={f_rv_far}")

# 5. Coast (sea coast within HAS_SEA_DIST 6.0 lifts; lake or far coast does not)
clean_place(MAIN_SID)
b = blob_of(MAIN_SID)
b["setting"]["coast"] = {"dist": 3.0, "kind": "beach", "lake": False}
set_blob(MAIN_SID, b)
f_co_sea, _ = eval_fortune(MAIN_SID, make_econ(MAIN_CID, band="lean", folk_d=10000))

clean_place(MAIN_SID)
b = blob_of(MAIN_SID)
b["setting"]["coast"] = {"dist": 2.0, "kind": "beach", "lake": True}
set_blob(MAIN_SID, b)
f_co_lake, _ = eval_fortune(MAIN_SID, make_econ(MAIN_CID, band="lean", folk_d=10000))
check("TR sea coast within HAS_SEA_DIST (6.0) lifts HOLDING -> THRIVING ('coast'); lake coast stays HOLDING",
      f_co_sea["state"] == tg.FORTUNE_THRIVING and "coast" in f_co_sea["reasons"]
      and f_co_lake["state"] == tg.FORTUNE_HOLDING and "coast" not in f_co_lake["reasons"],
      f"sea={f_co_sea} lake={f_co_lake}")

# 6. Home merchants present
clean_place(MAIN_SID)
f_tr_mer, _ = eval_fortune(
    MAIN_SID, make_econ(MAIN_CID, band="lean", folk_d=10000, merchants={MAIN_SID: ["m_probe_1"]})
)
check("TR home merchants present lifts HOLDING -> THRIVING ('merchants')",
      f_tr_mer["state"] == tg.FORTUNE_THRIVING and "merchants" in f_tr_mer["reasons"],
      f"{f_tr_mer}")

# 7. Active port not blockaded
_has_any_sea_port = bool(sea_lanes.ports(conn) or sea_lanes.potential_ports(conn))
check("TR active sea port exists when world has coastal settlements",
      (not _has_any_sea_port) or bool(PORT_SID and PORT_SID in sea_lanes.ports(conn)))
if PORT_SID and PORT_SID in sea_lanes.ports(conn):
    p_cid = county_of(PORT_SID)
    clean_place(PORT_SID)
    f_port_ok, _ = eval_fortune(PORT_SID, make_econ(p_cid, band="lean", folk_d=10000))
    check("TR active unblockaded port lifts HOLDING -> THRIVING ('port')",
          f_port_ok["state"] == tg.FORTUNE_THRIVING and "port" in f_port_ok["reasons"],
          f"{f_port_ok}")

# ===== KN: KNOCKS (-1 step each, lasting only their span) =========================================
print("\n-- KN: KNOCKS (-1 step each while in span) --")

# 1. refused_liberty: counts through day + 365, expires at day + 366, clears if granted
clean_place(MAIN_SID)
ref_day = next_day()
tlib.note_refusal(conn, MAIN_SID, "market", ref_day)
f_ref_0, p_ref_0 = eval_fortune(MAIN_SID, make_econ(MAIN_CID, band="enough"), d_ord=ref_day)
f_ref_hold_fail, p_ref_hold_fail = eval_fortune(
    MAIN_SID, make_econ(MAIN_CID, band="lean"), d_ord=ref_day + 30
)
f_ref_365, _ = eval_fortune(
    MAIN_SID, make_econ(MAIN_CID, band="enough"), d_ord=ref_day + tg.LIBERTY_REFUSAL_DAYS
)
f_ref_366, _ = eval_fortune(
    MAIN_SID, make_econ(MAIN_CID, band="enough"), d_ord=ref_day + tg.LIBERTY_REFUSAL_DAYS + 1
)
_MONTH_SEQ[0] = (ref_day + tg.LIBERTY_REFUSAL_DAYS + 60 - BASE_DAY) // 30
check("KN refused_liberty drops THRIVING->HOLDING and HOLDING->FAILING, counts at 365d, and expires at 366d",
      tg.LIBERTY_REFUSAL_DAYS == 365
      and f_ref_0["state"] == tg.FORTUNE_HOLDING and "refused_liberty" in f_ref_0["reasons"] and p_ref_0 == (True, 1.0)
      and f_ref_hold_fail["state"] == tg.FORTUNE_FAILING and p_ref_hold_fail == (False, 0.0)
      and f_ref_365["state"] == tg.FORTUNE_HOLDING and "refused_liberty" in f_ref_365["reasons"]
      and f_ref_366["state"] == tg.FORTUNE_THRIVING and "refused_liberty" not in f_ref_366["reasons"],
      f"0d={f_ref_0} 30d_lean={f_ref_hold_fail} 365d={f_ref_365} 366d={f_ref_366}")

clean_place(MAIN_SID)
d_grant = next_day()
tlib.note_refusal(conn, MAIN_SID, "election", d_grant)
tlib.grant(conn, MAIN_SID, "election", d_grant + 1)
f_ref_granted, _ = eval_fortune(MAIN_SID, make_econ(MAIN_CID, band="enough"), d_ord=d_grant + 30)
_MONTH_SEQ[0] = (d_grant + 60 - BASE_DAY) // 30
check("KN granting the refused liberty clears 'refused_liberty' immediately",
      f_ref_granted["state"] == tg.FORTUNE_THRIVING and "refused_liberty" not in f_ref_granted["reasons"],
      f"{f_ref_granted}")

# 2. reeve_overruled: counts for 365d when lord_names=False, ignored when lord_names=True, expires at 366d
clean_place(MAIN_SID)
ov_day = next_day()
reeve_choosing.save(conn, {
    MAIN_SID: {"state": "overruled", "lord_names": False, "answered_day": ov_day, "day": ov_day}
})
f_ov_on, _ = eval_fortune(MAIN_SID, make_econ(MAIN_CID, band="enough"), d_ord=ov_day)
f_ov_365, _ = eval_fortune(
    MAIN_SID, make_econ(MAIN_CID, band="enough"), d_ord=ov_day + tg.REEVE_OVERRULE_DAYS
)
f_ov_366, _ = eval_fortune(
    MAIN_SID, make_econ(MAIN_CID, band="enough"), d_ord=ov_day + tg.REEVE_OVERRULE_DAYS + 1
)
_MONTH_SEQ[0] = (ov_day + tg.REEVE_OVERRULE_DAYS + 60 - BASE_DAY) // 30
reeve_choosing.save(conn, {
    MAIN_SID: {"state": "overruled", "lord_names": True, "answered_day": next_day() - 1, "day": next_day() - 1}
})
f_ov_lord_names, _ = eval_fortune(MAIN_SID, make_econ(MAIN_CID, band="enough"))
reeve_choosing.save(conn, {})
check("KN reeve_overruled drops one step through 365d, expires at 366d, and ignores lord_names=True",
      f_ov_on["state"] == tg.FORTUNE_HOLDING and "reeve_overruled" in f_ov_on["reasons"]
      and f_ov_365["state"] == tg.FORTUNE_HOLDING and "reeve_overruled" in f_ov_365["reasons"]
      and f_ov_366["state"] == tg.FORTUNE_THRIVING and "reeve_overruled" not in f_ov_366["reasons"]
      and f_ov_lord_names["state"] == tg.FORTUNE_THRIVING and "reeve_overruled" not in f_ov_lord_names["reasons"],
      f"on={f_ov_on} 365d={f_ov_365} 366d={f_ov_366} lord_names={f_ov_lord_names}")

# 3. burnt_quarter: sheltering in bailey/kin/roof/green drops one step; rehoused ("empty") or dead clears
clean_place(MAIN_SID)
_shelter_ok = True
for _ref_kind in tg.BURNT_SHELTERING_REFUGES:
    b = blob_of(MAIN_SID)
    b[tg.BLOB_BURNT] = {ALIVE_CID: {"day": BASE_DAY, "cause": "raid", "refuge": _ref_kind, "where": ""}}
    set_blob(MAIN_SID, b)
    f_bq, _ = eval_fortune(MAIN_SID, make_econ(MAIN_CID, band="enough"))
    _shelter_ok &= (f_bq["state"] == tg.FORTUNE_HOLDING and "burnt_quarter" in f_bq["reasons"])
raid_burn.note_refuge(conn, MAIN_SID, [ALIVE_CID], "empty", "struct_rehoused")
f_bq_rehoused, _ = eval_fortune(MAIN_SID, make_econ(MAIN_CID, band="enough"))

# Dead soul in sheltering register no longer knocks
b = blob_of(MAIN_SID)
b[tg.BLOB_BURNT] = {ALIVE_CID: {"day": BASE_DAY, "cause": "raid", "refuge": "roof", "where": ""}}
set_blob(MAIN_SID, b)
conn.execute("MATCH (c:Character {id: $c}) SET c.is_dead = true", {"c": ALIVE_CID})
f_bq_dead, _ = eval_fortune(MAIN_SID, make_econ(MAIN_CID, band="enough"))
conn.execute("MATCH (c:Character {id: $c}) SET c.is_dead = false", {"c": ALIVE_CID})
check("KN burnt_quarter drops one step for bailey/kin/roof/green and clears when rehoused ('empty') or dead",
      _shelter_ok
      and f_bq_rehoused["state"] == tg.FORTUNE_THRIVING and "burnt_quarter" not in f_bq_rehoused["reasons"]
      and f_bq_dead["state"] == tg.FORTUNE_THRIVING and "burnt_quarter" not in f_bq_dead["reasons"],
      f"rehoused={f_bq_rehoused} dead={f_bq_dead}")

# 4. blockade: active port loses 'port' trade AND takes -1 'blockade' knock; non-port village unaffected
if PORT_SID:
    p_cid = county_of(PORT_SID)
    clean_place(PORT_SID)
    f_blk_thrive, _ = eval_fortune(PORT_SID, make_econ(p_cid, band="enough", blockade=[p_cid]))
    f_blk_hold, p_blk_hold = eval_fortune(PORT_SID, make_econ(p_cid, band="lean", blockade=[p_cid]))
    f_blk_clear, _ = eval_fortune(PORT_SID, make_econ(p_cid, band="lean", blockade=[]))
    clean_place(MAIN_SID)
    f_inland_blk, _ = eval_fortune(MAIN_SID, make_econ(MAIN_CID, band="enough", blockade=[MAIN_CID]))
    check("KN blockade drops active port THRIVING->HOLDING and HOLDING->FAILING, clears when lifted, spares non-ports",
          f_blk_thrive["state"] == tg.FORTUNE_HOLDING and "blockade" in f_blk_thrive["reasons"]
          and "port" not in f_blk_thrive["reasons"]
          and f_blk_hold["state"] == tg.FORTUNE_FAILING and p_blk_hold == (False, 0.0)
          and f_blk_clear["state"] == tg.FORTUNE_THRIVING and "port" in f_blk_clear["reasons"]
          and f_inland_blk["state"] == tg.FORTUNE_THRIVING and "blockade" not in f_inland_blk["reasons"],
          f"port_enough={f_blk_thrive} port_lean={f_blk_hold} clear={f_blk_clear} inland={f_inland_blk}")

# 5. Stacking knocks: two knocks drop THRIVING -> FAILING (clamped at 0)
clean_place(MAIN_SID)
d_stk = next_day()
tlib.note_refusal(conn, MAIN_SID, "market", d_stk)
reeve_choosing.save(conn, {
    MAIN_SID: {"state": "overruled", "lord_names": False, "answered_day": d_stk, "day": d_stk}
})
f_two_knocks, p_two_knocks = eval_fortune(MAIN_SID, make_econ(MAIN_CID, band="enough"), d_ord=d_stk)
reeve_choosing.save(conn, {})
check("KN two simultaneous knocks stack THRIVING -> FAILING (False, 0.0)",
      f_two_knocks["state"] == tg.FORTUNE_FAILING
      and "refused_liberty" in f_two_knocks["reasons"] and "reeve_overruled" in f_two_knocks["reasons"]
      and p_two_knocks == (False, 0.0),
      f"{f_two_knocks}")

# ===== OLD: absence of every new field & prospering() contract ====================================
print("\n-- OLD: absence of every new field gives today's result & prospering() contract --")
clean_place(MAIN_SID, banditry=None, dealt_empty=False)
b_old = blob_of(MAIN_SID)
b_old.pop("setting", None)
b_old.pop("liberties", None)
b_old.pop("liberties_refused", None)
b_old.pop(tg.BLOB_BURNT, None)
set_blob(MAIN_SID, b_old)
tlib.reset_memo()

# Reserve is people * FOLK_D_PER_HEAD (1000 * 2 = 2000)
ec_at_res = {"counties": {MAIN_CID: {"band": "enough", "folk_people": 1000, "folk_d": 2000, "ravaged_week": 0}}}
ec_mid = {"counties": {MAIN_CID: {"band": "enough", "folk_people": 1000, "folk_d": 10000, "ravaged_week": 0}}}
ec_rich = {"counties": {MAIN_CID: {"band": "enough", "folk_people": 1000, "folk_d": 200000, "ravaged_week": 0}}}
ec_poor = {"counties": {MAIN_CID: {"band": "enough", "folk_people": 1000, "folk_d": 0, "ravaged_week": 0}}}
ec_dearth = {"counties": {MAIN_CID: {"band": "dearth", "folk_people": 1000, "folk_d": 10000, "ravaged_week": 0}}}

_, p_at_res = eval_fortune(MAIN_SID, ec_at_res)
f_mid_old, p_mid = eval_fortune(MAIN_SID, ec_mid)
_, p_rich = eval_fortune(MAIN_SID, ec_rich)
_, p_old_poor = eval_fortune(MAIN_SID, ec_poor)
_, p_old_dearth = eval_fortune(MAIN_SID, ec_dearth)

expect_mid = 1.0 + max(0.0, min(1.0, econ.prosperity(ec_mid, MAIN_CID) - 1.0))
check("OLD missing setting/liberties/banditry/wm_hist/fin_state never fails by absence and matches today's contract",
      p_at_res == (True, 1.0)
      and p_mid[0] is True and abs(p_mid[1] - expect_mid) < 1e-9 and 1.0 < p_mid[1] < 2.0
      and p_rich == (True, 2.0)
      and p_old_poor == (False, 0.0)
      and p_old_dearth == (False, 0.0)
      and f_mid_old["state"] == tg.FORTUNE_THRIVING,
      f"res={p_at_res} mid={p_mid} rich={p_rich} poor={p_old_poor} dearth={p_old_dearth}")

# HOLDING strength is strictly 1.0 even when county folk purse is rich (folk_d=200000)
clean_place(MAIN_SID)
f_hold_rich, p_hold_rich = eval_fortune(MAIN_SID, make_econ(MAIN_CID, band="lean", people=1000, folk_d=200000))
check("OLD HOLDING contract returns (True, 1.0) even when folk purse is at 2.0 ceiling; SETTLERS_MINT stays False",
      f_hold_rich["state"] == tg.FORTUNE_HOLDING and p_hold_rich == (True, 1.0) and tg.SETTLERS_MINT is False,
      f"{f_hold_rich} {p_hold_rich} SETTLERS_MINT={tg.SETTLERS_MINT}")

# ===== ST: monthly blob stamp, fortune-key-only write, reason keys, determinism ===================
print("\n-- ST: monthly blob stamp, fortune-key-only write, and determinism --")
clean_place(MAIN_SID, extra_blob={"probe_sentinel": {"keep": "untouched", "n": 42}})
before_other = {k: v for k, v in blob_of(MAIN_SID).items() if k != tg.BLOB_FORTUNE}
fin_st = {}
d_m1 = (next_day() // 30) * 30 + 5       # day 5 inside month m1
_MONTH_SEQ[0] = (d_m1 - BASE_DAY) // 30 + 1
tg.month_step(conn, make_econ(MAIN_CID, band="enough", comforts=True), {}, fin_st,
              datetime.date.fromordinal(d_m1), only={MAIN_SID})
b_after_m1 = blob_of(MAIN_SID)
after_other = {k: v for k, v in b_after_m1.items() if k != tg.BLOB_FORTUNE}
f_m1 = b_after_m1.get(tg.BLOB_FORTUNE)

# Same month (d_m1 + 10 has the same // 30): month_step is idempotent and does NOT overwrite fortune
tg.month_step(conn, make_econ(MAIN_CID, band="famine"), {}, fin_st,
              datetime.date.fromordinal(d_m1 + 10), only={MAIN_SID})
f_m1_same = blob_of(MAIN_SID).get(tg.BLOB_FORTUNE)

# Next month (d_m1 + 30): updates fortune
tg.month_step(conn, make_econ(MAIN_CID, band="lean"), {}, fin_st,
              datetime.date.fromordinal(d_m1 + 30), only={MAIN_SID})
f_m2 = blob_of(MAIN_SID).get(tg.BLOB_FORTUNE)

check("ST blob['fortune'] is written once per month (same-month call is a no-op; next month updates)",
      isinstance(f_m1, dict) and f_m1.get("day") == d_m1 and f_m1 == f_m1_same
      and f_m2.get("day") == d_m1 + 30 and f_m2.get("state") == tg.FORTUNE_HOLDING,
      f"m1={f_m1} same={f_m1_same} m2={f_m2}")
check("ST only the 'fortune' key on the place's blob is changed (sibling keys preserved verbatim)",
      before_other == after_other and after_other.get("probe_sentinel") == {"keep": "untouched", "n": 42},
      f"diff={sorted(set(before_other) ^ set(after_other))}")
check("ST reason list contains short identifier keys only (no prose / whitespace)",
      bool(f_m1.get("reasons"))
      and all(isinstance(r, str) and r and " " not in r and r == r.lower() for r in f_m1["reasons"]),
      f"reasons={f_m1.get('reasons')}")

# Batch fortune write re-reads under the guard so a later write during the pass is never overwritten
clean_place(MAIN_SID)
clean_place(SIB_A)
_real_run = tg._Town.run
_pair = sorted({MAIN_SID, SIB_A})
_first_sid = _pair[0]


def _hooked_run(self):
    res = _real_run(self)
    if self.sid != _first_sid:
        b_mid = blob_of(_first_sid)
        b_mid["mid_pass_key"] = "kept"
        set_blob(_first_sid, b_mid)
    return res


d_guard = next_day()
tg._Town.run = _hooked_run
try:
    tg.month_step(conn, {
        "counties": {
            county_of(_pair[0]): {"band": "enough", "folk_people": 1000, "folk_d": 10000, "ravaged_week": 0},
            county_of(_pair[1]): {"band": "enough", "folk_people": 1000, "folk_d": 10000, "ravaged_week": 0},
        }
    }, {}, {}, datetime.date.fromordinal(d_guard), only=set(_pair))
finally:
    tg._Town.run = _real_run
b_guarded = blob_of(_first_sid)
check("ST fortune batch writes only 'fortune' onto the current blob without overwriting mid-pass writes",
      b_guarded.get("mid_pass_key") == "kept"
      and (b_guarded.get(tg.BLOB_FORTUNE) or {}).get("day") == d_guard,
      f"blob_keys={sorted(b_guarded)}")

# Determinism: two identical runs produce byte-identical fortune JSON
clean_place(MAIN_SID)
d_det = next_day()
tlib.grant(conn, MAIN_SID, "market", d_det - 20)
tlib.note_refusal(conn, MAIN_SID, "fair", d_det - 10)
tg.month_step(conn, make_econ(MAIN_CID, band="enough", comforts=False), {}, {},
              datetime.date.fromordinal(d_det), only={MAIN_SID})
det_run_1 = json.dumps(blob_of(MAIN_SID).get(tg.BLOB_FORTUNE), sort_keys=True)

clean_place(MAIN_SID)
tlib.grant(conn, MAIN_SID, "market", d_det - 20)
tlib.note_refusal(conn, MAIN_SID, "fair", d_det - 10)
tg.month_step(conn, make_econ(MAIN_CID, band="enough", comforts=False), {}, {},
              datetime.date.fromordinal(d_det), only={MAIN_SID})
det_run_2 = json.dumps(blob_of(MAIN_SID).get(tg.BLOB_FORTUNE), sort_keys=True)
check("ST determinism: two identical runs stamp identical blob['fortune'] JSON",
      det_run_1 == det_run_2, f"{det_run_1} vs {det_run_2}")

# ===== SIB: two towns of ONE county with different charters differ ================================
print("\n-- SIB: two places of one county with different charters differ --")
clean_place(SIB_A)
clean_place(SIB_B)
# If either SIB_A or SIB_B is an active sea port, pick/clear harbour on SIB_COUNTY so charters alone decide
_sib_ports = {s for s in (SIB_A, SIB_B) if s in sea_lanes.ports(conn)}
_saved_sib_cblob = None
if _sib_ports:
    _saved_sib_cblob = blob_of(SIB_COUNTY)
    # Only harbour-activated Towns can be toggled; a City is always a port, so grant charter to the non-port
    if SIB_B in _sib_ports and SIB_A not in _sib_ports:
        SIB_A, SIB_B = SIB_B, SIB_A
    elif SIB_A in _sib_ports and SIB_B in _sib_ports:
        cb = copy.deepcopy(_saved_sib_cblob)
        ((cb.get("works") or {}).get("built") or {}).pop("harbour", None)
        set_blob(SIB_COUNTY, cb)
        sea_lanes.invalidate(conn)

tlib.grant(conn, SIB_A, "market", BASE_DAY)
d_sib = next_day()
econ_sib = make_econ(SIB_COUNTY, band="lean", people=1000, folk_d=12000)
fin_sib = {}
tg.month_step(conn, econ_sib, {}, fin_sib, datetime.date.fromordinal(d_sib), only={SIB_A, SIB_B})
f_sib_a = blob_of(SIB_A).get(tg.BLOB_FORTUNE)
f_sib_b = blob_of(SIB_B).get(tg.BLOB_FORTUNE)

ctx_sib = tg._month_context(conn, econ_sib, d_sib)
p_sib_a = tg._Town(conn, SIB_A, TYPE[SIB_A], NAME[SIB_A], blob_of(SIB_A), SIB_COUNTY,
                   econ_sib, {}, d_sib, fin_state=fin_sib, ctx=ctx_sib).prospering()
p_sib_b = tg._Town(conn, SIB_B, TYPE[SIB_B], NAME[SIB_B], blob_of(SIB_B), SIB_COUNTY,
                   econ_sib, {}, d_sib, fin_state=fin_sib, ctx=ctx_sib).prospering()

if _saved_sib_cblob is not None:
    set_blob(SIB_COUNTY, _saved_sib_cblob)
    sea_lanes.invalidate(conn)

check("SIB in the SAME lean county, market-chartered place is THRIVING while unchartered sibling is HOLDING",
      county_of(SIB_A) == county_of(SIB_B) == SIB_COUNTY
      and f_sib_a["state"] == tg.FORTUNE_THRIVING and "market" in f_sib_a["reasons"]
      and f_sib_b["state"] == tg.FORTUNE_HOLDING and "market" not in f_sib_b["reasons"]
      and p_sib_a[0] is True and p_sib_a[1] > 1.0 and p_sib_b == (True, 1.0),
      f"A={f_sib_a} {p_sib_a} vs B={f_sib_b} {p_sib_b}")

print(f"\n{len(PASSED)} passed, {len(FAILED)} failed")
if FAILED:
    print("FAILED:")
    for f_ in FAILED:
        print("  " + f_)
sys.exit(1 if FAILED else 0)
