"""Offline probe for P3 PORT CUSTOMS (`db/customs.py`, `customs_api.py`, `cogs._log_cog`).

Fixtures on the world copy: a Customs House, Port Authority, and Docks (plus a
room and an Inn) in a town of the lord's own county, a second town in his own
county (for `port_sid` town scoping), and a Customs House in another lord's
county. Every node CREATE goes through `probe_fixtures.create_full` or
`insert_placeholder_char` (Kuzu Law #10).

Checks
  G. GATES    G1 refused on the street; G2 refused inside a non-customs building;
              G3 refused when structure_id names a building the lord is outside;
              G4 refused when no officer is inside; G5 allowed inside Structure
              and Room when officer is present; G6 refused when officer steps out
              into the street (`character_locations`); G7 refused when officer is
              dead; G8 Port Authority (Harbormaster / Harbourmaster) and Docks
              (Dockmaster) also open; G9 a lord standing inside another county's
              Customs House gets a refusal (`not_yours`) with a reason on both
              GET ledger and POST search.
  L. LEDGER   L1 `cogs.on_arrival` writes `port_sid`, `good`, `units` to
              `cog_log` across merchant, lord's, and outland arrivals;
              L2 ledger scopes to `port_sid` (excluding another town in the same
              county and non-landing rows) and formats cargo & customs paid;
              L3 old `cog_log` entries lacking `port_sid`, `good`, `units` do
              not crash and show `'cargo not recorded'`.
  S. SEARCH   S1 searching a paid ship reports clean, opens no case/deed;
              S2 searching an exempt ship reports clean, opens no case/deed;
              S3 searching an unpaid non-exempt ship records `smuggling` with
              the weekly tag `cog_{cog_id}_d{day}`, teaches the lord (`saw`),
              marks `lord_told`, and prevents `market_crimes.weekly()` from
              double-minting; S4 when `market_crimes.weekly()` already minted
              the background smuggling case, searching converges on that SAME
              deed & case and flips `lord_told` + `KNOWS_DEED`; S5 each landing
              is searched once (even across buildings of the same port);
              S6 searching an old `cog_log` entry without the new fields works.

Run:
    backend/.venv/Scripts/python.exe backend/db/run_probes.py --probe customs_probe
"""
import datetime
import json
import os
import sys

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))
if not os.environ.get("SOVEREIGN_WORLD_DIR"):
    print("REFUSING to run: SOVEREIGN_WORLD_DIR unset - use the runner "
          "(the live world must never be opened by a probe).")
    sys.exit(2)
os.environ.setdefault("SOVEREIGN_NO_LLM", "1")

import main  # noqa: E402  - boots the world copy with full lazy schema
import customs_api  # noqa: E402
import move_engine  # noqa: E402
from db import (  # noqa: E402
    cogs,
    customs,
    deeds,
    econ,
    finance_model as fm,
    justice_engine as je,
    market_crimes,
    probe_fixtures,
    purse,
    tolls,
)
from db.placeholder_generator import insert_placeholder_char  # noqa: E402

conn = main.conn
customs_api.configure(conn)
NEGATIVE = os.environ.get("CUSTOMS_NEGATIVE") == "1"
fails: list[str] = []
TOTAL = 0


def check(label: str, ok: bool, detail: str = "") -> None:
    global TOTAL
    TOTAL += 1
    print(f"  [{'PASS' if ok else 'FAIL'}] {label}" + (f" ({detail})" if detail and not ok else ""))
    if not ok:
        fails.append(label)


def q(query: str, params: dict | None = None) -> list:
    res = conn.execute(query, params or {})
    out = []
    while res.has_next():
        out.append(res.get_next())
    return out


def one(query: str, params: dict | None = None):
    r = q(query, params)
    return r[0] if r else None


def node(nid: str, name: str, ntype: str, parent: str, blob: dict | None = None) -> str:
    probe_fixtures.create_full(conn, "LocationNode", {
        "id": nid,
        "name": name,
        "type": ntype,
        "blob": json.dumps(blob or {}),
    })
    conn.execute(
        "MATCH (p:LocationNode {id: $p}), (c:LocationNode {id: $c}) "
        "CREATE (p)-[:CONTAINS]->(c)",
        {"p": parent, "c": nid},
    )
    return nid


def soul(cid: str, name: str, roles: list[str], g: int = 0) -> str:
    insert_placeholder_char(conn, cid, name, datetime.date(1030, 1, 1), "Male", roles=roles)
    conn.execute(
        "MATCH (c:Character {id: $c}) SET c.gold = $g, c.is_placeholder = false",
        {"c": cid, "g": int(g)},
    )
    return cid


def put(cid: str, where: str) -> None:
    move_engine._write_both(cid, where)
    main.character_locations[cid] = where


# ---------------------------------------------------------------------------
# Locate player, own county, and another lord's county on ANY world
# ---------------------------------------------------------------------------
prow = one("MATCH (c:Character) WHERE 'Player' IN c.roles RETURN c.id ORDER BY c.id LIMIT 1")
if not prow:
    print("SKIP: world has no Player character")
    sys.exit(0)
pid = str(prow[0])

held = tolls.held_titles(conn, pid)
all_counties = [
    (str(r[0]), str(r[1] or ""))
    for r in q("MATCH (c:LocationNode) WHERE c.type = 'County' RETURN c.id, coalesce(c.name, '') ORDER BY c.id")
]
if len(all_counties) < 2:
    print("SKIP: world has fewer than two counties")
    sys.exit(0)

own_county = ""
other_county = ""
for cid, _cname in all_counties:
    ct = tolls.county_title(conn, cid)
    is_mine = (ct in held) if ct else (je._county_lord(conn, cid)[0] == pid)
    if is_mine and not own_county:
        own_county = cid
    elif not is_mine and not other_county:
        other_county = cid

if not own_county or not other_county or not tolls.county_title(conn, own_county):
    print(f"SKIP: need one own county with Count title and one other county (own={own_county!r}, other={other_county!r})")
    sys.exit(0)

own_title = str(tolls.county_title(conn, own_county))


def ensure_town(county_id: str, fallback_id: str, fallback_name: str) -> str:
    trow = one(
        "MATCH (c:LocationNode {id: $c})-[:CONTAINS]->(s:LocationNode) "
        "WHERE s.type IN ['Settlement', 'Village'] RETURN s.id ORDER BY s.id LIMIT 1",
        {"c": county_id},
    )
    if trow and trow[0]:
        return str(trow[0])
    return node(fallback_id, fallback_name, "Settlement", county_id, {"county_id": county_id})


town_a = ensure_town(own_county, "-cst_town_a", "Port Haven")
town_a2 = node("-cst_town_a2", "East Creek", "Settlement", own_county, {"county_id": own_county})
town_b = ensure_town(other_county, "-cst_town_b", "Stranger Port")

# Buildings in own town_a, second own town_a2, and foreign town_b
ch_a = node("-cst_ch_a", "The Customs House", "Structure", town_a,
            {"charter_subcategory": "Customs House"})
ch_a_room = node("-cst_ch_a_rm", "Counting Room", "Room", ch_a, {})
pa_a = node("-cst_pa_a", "The Port Authority", "Structure", town_a,
            {"charter_subcategory": "Port Authority"})
dk_a = node("-cst_dk_a", "The Docks", "Structure", town_a,
            {"charter_subcategory": "Docks"})
inn_a = node("-cst_inn_a", "The Salt Barrel", "Structure", town_a,
             {"charter_subcategory": "Inn"})
dk_a2 = node("-cst_dk_a2", "East Creek Docks", "Structure", town_a2,
             {"charter_subcategory": "Docks"})
ch_b = node("-cst_ch_b", "Foreign Customs House", "Structure", town_b,
            {"charter_subcategory": "Customs House"})

# Officers & shipmasters
off_ch_a = soul("ch_cst_off_a", "Oswin Customs", ["Resident", "Customs Officer"], g=50)
off_pa_a = soul("ch_cst_pa_a", "Hildebrand Port", ["Resident", "Harbourmaster"], g=50)
off_dk_a = soul("ch_cst_dk_a", "Dunstan Dock", ["Resident", "Dockmaster"], g=50)
off_dk_a2 = soul("ch_cst_dk_a2", "Edric Creek", ["Resident", "Dockmaster"], g=50)
off_ch_b = soul("ch_cst_off_b", "Giles Foreign", ["Resident", "Customs Officer"], g=50)

m_paid = soul("ch_cst_mpaid", "Wulfgar Fairwind", ["Resident", "Shipmaster"], g=500)
m_smug = soul("ch_cst_msmug", "Ragnar Nighttide", ["Resident", "Shipmaster"], g=500)
m_out = soul("ch_cst_mout", "Benoit Outlander", ["Resident", "Shipmaster"], g=500)
m_lord = soul("ch_cst_mlord", "Aldhelm Keel", ["Resident", "Shipmaster"], g=500)
m_other = soul("ch_cst_mother", "Cuthbert Creek", ["Resident", "Shipmaster"], g=500)
m_old = soul("ch_cst_mold", "Sigeberht Oldlog", ["Resident", "Shipmaster"], g=500)

put(off_pa_a, pa_a)
put(off_dk_a, dk_a)
put(off_dk_a2, dk_a2)
put(off_ch_b, ch_b)
# Start off_ch_a outside ch_a so G4 can test empty desk first
put(off_ch_a, town_a)

today_ord = int(econ.world_date(conn)[0])

# ---------------------------------------------------------------------------
print("\n=== G. Access gates ===")
put(pid, town_a)
r = customs_api.customs_ledger()
check("G1 refused when standing on the town street",
      not r["ok"] and r["not_here"] and r["code"] == "not_customs", str(r))

put(pid, inn_a)
r = customs_api.customs_ledger(structure_id=inn_a)
check("G2 refused inside a non-customs building (Inn)",
      not r["ok"] and r["not_here"] and r["code"] == "not_customs", str(r))

put(pid, town_a)
r = customs_api.customs_ledger(structure_id=ch_a)
check("G3 refused when structure_id names a customs house the lord stands outside",
      not r["ok"] and r["not_here"] and r["code"] == "not_inside", str(r))

put(pid, ch_a)
r = customs_api.customs_ledger(structure_id=ch_a)
check("G4 refused inside Customs House when its officer is not inside",
      not r["ok"] and r["no_officer"] and r["code"] == "no_officer" and bool(r["reason"]), str(r))

put(off_ch_a, ch_a_room)
r_struct = customs_api.customs_ledger(structure_id=ch_a)
put(pid, ch_a_room)
r_room = customs_api.customs_ledger(structure_id=ch_a)
r_infer = customs_api.customs_ledger()
check("G5 allowed on Structure and in Room when living Customs Officer is inside",
      r_struct["ok"] and r_room["ok"] and r_infer["ok"]
      and r_room["officer"]["cid"] == off_ch_a, str(r_room))

# Officer steps out in live character_locations while LOCATED_IN stays in DB
main.character_locations[off_ch_a] = town_a
r_step = customs_api.customs_ledger(structure_id=ch_a)
main.character_locations[off_ch_a] = ch_a_room
check("G6 refused when officer stepped out onto the street in live character_locations",
      not r_step["ok"] and r_step["no_officer"], str(r_step))

conn.execute("MATCH (c:Character {id: $c}) SET c.is_dead = true", {"c": off_ch_a})
r_dead = customs_api.customs_ledger(structure_id=ch_a)
conn.execute("MATCH (c:Character {id: $c}) SET c.is_dead = false", {"c": off_ch_a})
check("G7 refused when the building's officer is dead",
      not r_dead["ok"] and r_dead["no_officer"], str(r_dead))

put(pid, pa_a)
r_pa = customs_api.customs_ledger(structure_id=pa_a)
put(pid, dk_a)
r_dk = customs_api.customs_ledger(structure_id=dk_a)
check("G8 Port Authority (Harbourmaster) and Docks (Dockmaster) open their ledgers too",
      r_pa["ok"] and r_pa["officer"]["cid"] == off_pa_a
      and r_dk["ok"] and r_dk["officer"]["cid"] == off_dk_a,
      f"pa={r_pa.get('ok')}, dk={r_dk.get('ok')}")

put(pid, ch_b)
r_other_get = customs_api.customs_ledger(structure_id=ch_b)
r_other_post = customs_api.customs_search(
    customs_api.CustomsSearchBody(structure_id=ch_b, cog_id="any_cog")
)
check("G9 lord standing inside another county's Customs House is refused with a reason",
      not r_other_get["ok"] and r_other_get["not_yours"] and r_other_get["code"] == "wrong_county"
      and bool(r_other_get["reason"])
      and not r_other_post["ok"] and r_other_post["not_yours"] and bool(r_other_post["reason"]),
      f"get={r_other_get}, post={r_other_post}")

# ---------------------------------------------------------------------------
print("\n=== L. Arrivals in cog_log & ledger formatting ===")
est = econ.load(conn)
if not int(est.get("seeded_day") or 0) or not est.get("counties"):
    econ.ensure_seeded(conn, est)
est["cog_log"] = []
est["deed_marks"] = {}
# Ensure own_county folk purse can pay for landed cargoes so customs_d > 0 on paid runs
purse.transfer(conn, None, (purse.FOLK, own_county), 50000, "probe_folk_seed", econ_st=est)
econ.save(conn, est)

# 1) Paid merchant cog arrival at town_a
cogs.on_arrival(conn, {
    "trip_id": "probe_paid_run",
    "cog_id": "cog_paid_1",
    "kind": cogs.KIND,
    "char_id": m_paid,
    "to": town_a,
    "force_evade_customs": False,
    "cargo": {
        "cog_id": "cog_paid_1",
        "cog_type": "merchant",
        "dest_port": town_a,
        "dest_county": own_county,
        "origin_county": other_county,
        "good": "salt_sack",
        "units": 20.0,
    },
}, day_ord=today_ord - 3)

# 2) Smuggled merchant cog arrival at town_a (unpaid, not exempt)
cogs.on_arrival(conn, {
    "trip_id": "probe_smug_run",
    "cog_id": "cog_smug_1",
    "kind": cogs.KIND,
    "char_id": m_smug,
    "to": town_a,
    "force_evade_customs": True,
    "cargo": {
        "cog_id": "cog_smug_1",
        "cog_type": "merchant",
        "dest_port": town_a,
        "dest_county": own_county,
        "origin_county": other_county,
        "good": "wine_cask",
        "units": 12.0,
    },
}, day_ord=today_ord - 2)

# 3) Smuggled outland cog arrival at town_a (for weekly-first convergence test)
cogs.on_arrival(conn, {
    "trip_id": "probe_out_run",
    "cog_id": "cog_out_1",
    "kind": cogs.KIND,
    "outland": True,
    "char_id": m_out,
    "to": town_a,
    "force_evade_customs": True,
    "cargo": {
        "cog_id": "cog_out_1",
        "cog_type": "outland",
        "outland": True,
        "dest_port": town_a,
        "dest_county": own_county,
        "goods": {"furs_bale": 10.0, "spice_box": 5.0},
    },
}, day_ord=today_ord - 1)

# 4) Lord's own cog arrival at town_a (exempt in own county)
cogs.on_arrival(conn, {
    "trip_id": "probe_lord_run",
    "cog_id": "cog_lord_1",
    "kind": cogs.KIND,
    "char_id": m_lord,
    "to": town_a,
    "force_evade_customs": False,
    "cargo": {
        "cog_id": "cog_lord_1",
        "cog_type": "lord",
        "owner_title": own_title,
        "sponsor_cid": pid,
        "dest_port": town_a,
        "dest_county": own_county,
        "origin_county": other_county,
        "good": "grain_sack",
        "units": 25.0,
    },
}, day_ord=today_ord - 1)

# 5) Merchant cog arrival at ANOTHER town (town_a2) in the SAME county
cogs.on_arrival(conn, {
    "trip_id": "probe_other_town_run",
    "cog_id": "cog_town_a2",
    "kind": cogs.KIND,
    "char_id": m_other,
    "to": town_a2,
    "force_evade_customs": False,
    "cargo": {
        "cog_id": "cog_town_a2",
        "cog_type": "merchant",
        "dest_port": town_a2,
        "dest_county": own_county,
        "origin_county": other_county,
        "good": "wool_sack",
        "units": 10.0,
    },
}, day_ord=today_ord)

# Re-seat shipmasters away from ch_a just in case, and append legacy & non-landing rows
est = econ.load(conn)
logged_by_id = {e.get("cog_id"): e for e in est["cog_log"]}
check("L1 cogs.on_arrival writes port_sid, good, and units to cog_log",
      logged_by_id.get("cog_paid_1", {}).get("port_sid") == town_a
      and logged_by_id.get("cog_paid_1", {}).get("good") == "salt_sack"
      and logged_by_id.get("cog_paid_1", {}).get("units") == 20.0
      and int(logged_by_id.get("cog_paid_1", {}).get("customs_d") or 0) > 0
      and logged_by_id.get("cog_smug_1", {}).get("port_sid") == town_a
      and logged_by_id.get("cog_smug_1", {}).get("good") == "wine_cask"
      and logged_by_id.get("cog_smug_1", {}).get("units") == 12.0
      and logged_by_id.get("cog_out_1", {}).get("port_sid") == town_a
      and logged_by_id.get("cog_out_1", {}).get("good") == "furs_bale"
      and logged_by_id.get("cog_out_1", {}).get("units") == 15.0
      and logged_by_id.get("cog_lord_1", {}).get("port_sid") == town_a
      and logged_by_id.get("cog_lord_1", {}).get("good") == "grain_sack"
      and logged_by_id.get("cog_lord_1", {}).get("units") == 25.0
      and logged_by_id.get("cog_lord_1", {}).get("exempt") is True,
      str(logged_by_id))

# Append an old pre-P3 cog_log entry (no port_sid, no good, no units) + a partial row + a sold_d row
est["cog_log"].append({
    "cog_id": "cog_legacy_smug",
    "master": m_old,
    "port_county": own_county,
    "customs_d": 0,
    "day": today_ord - 4,
    "exempt": False,
})
est["cog_log"].append({
    "cog_id": "cog_legacy_paid",
    "master": m_paid,
    "port_county": own_county,
    "good": None,
    "units": None,
    "customs_d": 18,
    "day": today_ord - 5,
    "exempt": False,
})
est["cog_log"].append({
    "cog_id": "cog_sold_ignore",
    "master": m_paid,
    "port_county": own_county,
    "port_sid": town_a,
    "sold_d": 1200,
    "day": today_ord,
})
econ.save(conn, est)

put(pid, ch_a_room)
led = customs_api.customs_ledger(structure_id=ch_a)
entries = led.get("entries") or []
by_cog = {e["cog_id"]: e for e in entries}

put(pid, dk_a2)
led_a2 = customs_api.customs_ledger(structure_id=dk_a2)
by_cog_a2 = {e["cog_id"]: e for e in (led_a2.get("entries") or [])}

check("L2 ledger scopes to port_sid, skips non-landing rows, and formats cargo & customs paid",
      led["ok"]
      and "cog_paid_1" in by_cog and by_cog["cog_paid_1"]["cargo"] == "20 of salt"
      and by_cog["cog_paid_1"]["customs_s"] == fm.fmt_lsd(by_cog["cog_paid_1"]["customs_d"])
      and "cog_smug_1" in by_cog and by_cog["cog_smug_1"]["cargo"] == "12 of wine"
      and by_cog["cog_smug_1"]["customs_d"] == 0 and not by_cog["cog_smug_1"]["exempt"]
      and "cog_lord_1" in by_cog and by_cog["cog_lord_1"]["customs_s"] == "exempt"
      and "cog_town_a2" not in by_cog and "cog_town_a2" in by_cog_a2
      and "cog_sold_ignore" not in by_cog,
      str([e["cog_id"] for e in entries]))

check("L3 old cog_log entries without port_sid/good/units do not crash and show 'cargo not recorded'",
      "cog_legacy_smug" in by_cog and by_cog["cog_legacy_smug"]["cargo"] == "cargo not recorded"
      and "cog_legacy_paid" in by_cog and by_cog["cog_legacy_paid"]["cargo"] == "cargo not recorded",
      str({k: by_cog.get(k) for k in ("cog_legacy_smug", "cog_legacy_paid")}))

# ---------------------------------------------------------------------------
print("\n=== S. Searching landings & one-store smuggling convergence ===")
_orig_mark_told = je.mark_lord_told
if NEGATIVE:
    je.mark_lord_told = lambda *_a, **_k: False

put(pid, ch_a_room)

# S1: Clean paid ship
cases_before = len(q("MATCH (k:CaseNode) WHERE k.accused_id = $m RETURN k.id ORDER BY k.id", {"m": m_paid}))
s_paid = customs_api.customs_search(customs_api.CustomsSearchBody(
    structure_id=ch_a,
    landing_id=by_cog["cog_paid_1"]["landing_id"],
))
cases_after = len(q("MATCH (k:CaseNode) WHERE k.accused_id = $m RETURN k.id ORDER BY k.id", {"m": m_paid}))
check("S1 searching a paid ship reports clean and opens no case",
      s_paid["ok"] and s_paid["clean"] and not s_paid["smuggled"]
      and not s_paid["case_id"] and cases_after == cases_before,
      str(s_paid))

# S2: Clean exempt ship
cases_lord0 = len(q("MATCH (k:CaseNode) WHERE k.accused_id = $m RETURN k.id ORDER BY k.id", {"m": m_lord}))
s_exempt = customs_api.customs_search(customs_api.CustomsSearchBody(
    structure_id=ch_a,
    landing_id=by_cog["cog_lord_1"]["landing_id"],
))
cases_lord1 = len(q("MATCH (k:CaseNode) WHERE k.accused_id = $m RETURN k.id ORDER BY k.id", {"m": m_lord}))
check("S2 searching an exempt cog reports clean and opens no case",
      s_exempt["ok"] and s_exempt["clean"] and not s_exempt["smuggled"]
      and cases_lord1 == cases_lord0,
      str(s_exempt))

# S3: Smuggled ship searched by the lord BEFORE weekly pass
s_smug = customs_api.customs_search(customs_api.CustomsSearchBody(
    structure_id=ch_a,
    landing_id=by_cog["cog_smug_1"]["landing_id"],
))
exp_day_smug = today_ord - 2
exp_tag_smug = f"cog_cog_smug_1_d{exp_day_smug}"
exp_deed_smug = f"deed_smuggling_{own_county}_{m_smug}_{exp_tag_smug}"
exp_case_smug = f"case_smuggling_{own_county}_{m_smug}_{exp_tag_smug}"
smug_case_obj = je.case_of(conn, exp_case_smug)
# Run weekly pass after search: must NOT re-mint cog_smug_1 (and WILL mint cog_out_1!)
est_w = econ.load(conn)
w_res = market_crimes.weekly(conn, est_w, {}, today_ord)
econ.save(conn, est_w)
smug_cases_all = q("MATCH (k:CaseNode) WHERE k.accused_id = $m RETURN k.id ORDER BY k.id", {"m": m_smug})

check("S3 unpaid non-exempt search mints smuggling with weekly tag, learns ('saw'), marks lord_told, and blocks weekly duplicate",
      s_smug["ok"] and s_smug["smuggled"] and not s_smug["clean"]
      and s_smug["deed_id"] == exp_deed_smug
      and s_smug["case_id"] == exp_case_smug
      and deeds.via_of(conn, pid, exp_deed_smug) == "saw"
      and smug_case_obj is not None
      and bool((smug_case_obj.get("detail_obj") or {}).get("lord_told"))
      and je.lord_told(conn, pid, smug_case_obj)
      and len(smug_cases_all) == 1
      and not any(c.get("actor") == m_smug for c in w_res.get("crimes", [])),
      f"res={s_smug}, case={smug_case_obj}, weekly={w_res}")

# S4: Outland unpaid cog was ALREADY minted by market_crimes.weekly() above; now lord searches it!
exp_day_out = today_ord - 1
exp_tag_out = f"cog_cog_out_1_d{exp_day_out}"
exp_deed_out = f"deed_smuggling_{own_county}_{m_out}_{exp_tag_out}"
exp_case_out = f"case_smuggling_{own_county}_{m_out}_{exp_tag_out}"
pre_case_out = je.case_of(conn, exp_case_out)
pre_untold = pre_case_out is not None and not (pre_case_out.get("detail_obj") or {}).get("lord_told")
pre_unknown = deeds.via_of(conn, pid, exp_deed_out) == ""

s_out = customs_api.customs_search(customs_api.CustomsSearchBody(
    structure_id=ch_a,
    landing_id=by_cog["cog_out_1"]["landing_id"],
))
post_case_out = je.case_of(conn, exp_case_out)
out_cases_all = q("MATCH (k:CaseNode) WHERE k.accused_id = $m RETURN k.id ORDER BY k.id", {"m": m_out})
check("S4 when weekly() already minted the smuggling deed/case, searching converges on that SAME deed/case and tells the lord",
      pre_untold and pre_unknown
      and s_out["ok"] and s_out["smuggled"]
      and s_out["deed_id"] == exp_deed_out
      and s_out["case_id"] == exp_case_out
      and len(out_cases_all) == 1
      and deeds.via_of(conn, pid, exp_deed_out) == "saw"
      and bool((post_case_out or {}).get("detail_obj", {}).get("lord_told")),
      f"pre_untold={pre_untold}, pre_unknown={pre_unknown}, s_out={s_out}")

# S5: Each landing searched once (both in Customs House and after walking to Docks)
s_twice_same = customs_api.customs_search(customs_api.CustomsSearchBody(
    structure_id=ch_a,
    landing_id=by_cog["cog_smug_1"]["landing_id"],
))
put(pid, dk_a)
s_twice_docks = customs_api.customs_search(customs_api.CustomsSearchBody(
    structure_id=dk_a,
    cog_id="cog_paid_1",
))
led_after = customs_api.customs_ledger(structure_id=dk_a)
after_map = {e["cog_id"]: e for e in led_after["entries"]}
check("S5 each landing can be searched only once (including from another customs building of the port)",
      not s_twice_same["ok"] and s_twice_same.get("already_searched") is True
      and not s_twice_docks["ok"] and s_twice_docks.get("already_searched") is True
      and after_map["cog_smug_1"]["searched"] is True and after_map["cog_smug_1"]["outcome"] == "smuggled"
      and after_map["cog_paid_1"]["searched"] is True and after_map["cog_paid_1"]["outcome"] == "clean",
      f"same={s_twice_same}, docks={s_twice_docks}")

# S6: Searching an old cog_log entry without port_sid/good/units works cleanly
s_legacy = customs.search_ship(
    conn,
    pid,
    dk_a,
    landing_id=by_cog["cog_legacy_smug"]["landing_id"],
    locations=main.character_locations,
)
check("S6 searching an old cog_log entry without port_sid/good/units succeeds and opens its case",
      s_legacy["ok"] and s_legacy["smuggled"] and s_legacy["cargo"] == "cargo not recorded"
      and bool(s_legacy["case_id"]),
      str(s_legacy))

# ---- F23 / F27 (towns-m2m6 fixes) ---------------------------------------------------------------
# F23a: an honest ship can owe 0. A new-style entry carries `evaded`; only it convicts.
est_h = econ.load(conn)
est_h["cog_log"].append({
    "cog_id": "cog_honest_zero", "master": m_paid, "port_county": own_county, "port_sid": town_a,
    "good": "salt_sack", "units": 4.0, "customs_d": 0, "evaded": False, "day": today_ord - 6,
    "exempt": False,
})
est_h["cog_log"].append({
    "cog_id": "cog_evader_new", "master": m_paid, "port_county": own_county, "port_sid": town_a,
    "good": "salt_sack", "units": 4.0, "customs_d": 0, "evaded": True, "day": today_ord - 7,
    "exempt": False,
})
econ.save(conn, est_h)
elig = [e["cog_id"] for e in market_crimes._eligible_smuggling_entries(econ.load(conn), {}, today_ord)]
check("F23a the weekly pass reads the SAME flag: an honest ship that owed 0 is not eligible, an evader is, "
      "and an old entry without the flag keeps the old rule",
      "cog_honest_zero" not in elig and "cog_evader_new" in elig and "cog_legacy_smug" in elig,
      str(elig))
put(pid, dk_a)
led_h = customs_api.customs_ledger(structure_id=dk_a)
by_h = {e["cog_id"]: e for e in led_h["entries"]}
s_h = customs_api.customs_search(customs_api.CustomsSearchBody(
    structure_id=dk_a, landing_id=by_h["cog_honest_zero"]["landing_id"]))
s_e = customs_api.customs_search(customs_api.CustomsSearchBody(
    structure_id=dk_a, landing_id=by_h["cog_evader_new"]["landing_id"]))
check("F23a search convicts only on the evaded flag: owed-nothing is clean (and says so), the evader is smuggled",
      s_h["ok"] and s_h["clean"] and not s_h["smuggled"] and "nothing was owed" in s_h["message"]
      and s_e["ok"] and s_e["smuggled"], f"{s_h} / {s_e}")
fresh_log = {e.get("cog_id"): e for e in econ.load(conn)["cog_log"]}
check("F23a cogs logs the flag on every landing: the forced evader true, the paid ship false",
      fresh_log["cog_smug_1"].get("evaded") is True and fresh_log["cog_paid_1"].get("evaded") is False
      and fresh_log["cog_out_1"].get("evaded") is True, str({k: v.get("evaded") for k, v in fresh_log.items()}))
# F23b: the outland cog's whole cargo
out_e = by_h.get("cog_out_1") or next((e for e in led_h["entries"] if e["cog_id"] == "cog_out_1"), {})
check("F23b an outland cog's multi-good cargo is logged as a map and the ledger shows both goods",
      (fresh_log["cog_out_1"].get("goods") or {}).get("furs_bale") == 10.0
      and (fresh_log["cog_out_1"].get("goods") or {}).get("spice_box") == 5.0
      and len(out_e.get("goods") or []) == 2 and "10 of" in out_e.get("cargo", "")
      and "5 of" in out_e.get("cargo", ""), str(out_e))
# F27: the officer is named only if met; the house is shut at night
off = (led_h.get("officer") or {})
real_nm = (q("MATCH (c:Character {id: $c}) RETURN c.name", {"c": off.get("cid")}) or [[""]])[0][0]
check("F27 the customs officer goes through perceived_npc: an unmet officer is not named",
      "known" in off and (off.get("known") or off.get("name") != real_nm), str(off))
t_before = q("MATCH (g:GameState) RETURN g.current_time")[0][0]
conn.execute("MATCH (g:GameState) SET g.current_time = 60")
led_night = customs_api.customs_ledger(structure_id=dk_a)
conn.execute("MATCH (g:GameState) SET g.current_time = $t", {"t": t_before})
check("F27 the customs house is shut for the night (like the muster yard and the mill)",
      led_night["ok"] is False and led_night.get("code") == "night", str(led_night))

je.mark_lord_told = _orig_mark_told
print(f"\n{TOTAL - len(fails)}/{TOTAL} checks passed")
if fails:
    print("FAILED:", *fails, sep="\n  ")
    sys.exit(1)
