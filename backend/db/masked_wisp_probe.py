"""Masked wisp probe — unmet placeholder figures, child sizing, sex & labels (OI-2687, bug 20261209-161502).

Pins the contract that unmet LOD placeholder souls:
  M1  physique.figure_of still emits {sex, age_bucket, ...} when a placeholder's
      physique sheet is empty, rather than returning None and defaulting the wisp
      to adult male stature.
  M2  masked_presence.masked_in_room labels un-roled household children with
      age/sex-aware stranger descriptors ("A boy", "A girl") instead of falling
      back to "A servant", while roled staff keep their livery ("A handmaid").
  M3  masked_presence.attach_masked_figures populates `figure` on unmet
      placeholder presence dicts with real age_bucket ("child"/"adult") and sex.
  M4  room_preload.preload_for_room emits real `figure` and labels for unmet
      placeholders rather than hardcoding `"figure": None`.

Runs on a COPY of the world (never the live file):
    backend/.venv/Scripts/python.exe backend/db/run_probes.py --probe masked_wisp_probe
"""
import datetime
import json
import os
import sys

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))

if not os.environ.get("SOVEREIGN_WORLD_DIR"):
    print("REFUSING to run: SOVEREIGN_WORLD_DIR unset — use run_probes.py "
          "(the live world must never be opened by a probe).")
    sys.exit(2)
os.environ.setdefault("SOVEREIGN_NO_LLM", "1")

from db import masked_presence as mp  # noqa: E402
from db import physique as phys  # noqa: E402

PASSED, FAILED = [], []


def check(name, cond, detail=""):
    (PASSED if cond else FAILED).append(name)
    print(("PASS " if cond else "FAIL ") + name + (f" — {detail}" if detail and not cond else ""))


# ---------------------------------------------------------------------------
# M1: Pure physique.figure_of fallback when physique sheet is empty
# ---------------------------------------------------------------------------
f_boy = phys.figure_of(None, "Male", 7)
f_girl = phys.figure_of({}, "Female", 9)
f_woman = phys.figure_of(None, "Female", 28, ["Strong"])
f_empty = phys.figure_of(None, None, None)

check("M1a figure_of(None, 'Male', 7) emits child male figure",
      isinstance(f_boy, dict) and f_boy.get("age_bucket") == "child" and f_boy.get("sex") == "m",
      str(f_boy))
check("M1b figure_of({}, 'Female', 9) emits child female figure",
      isinstance(f_girl, dict) and f_girl.get("age_bucket") == "child" and f_girl.get("sex") == "f",
      str(f_girl))
check("M1c figure_of(None, 'Female', 28, ['Strong']) preserves sex, adult bucket, frame",
      isinstance(f_woman, dict) and f_woman.get("age_bucket") == "adult"
      and f_woman.get("sex") == "f" and f_woman.get("frame") == "strong",
      str(f_woman))
check("M1d figure_of(None, None, None) still returns None", f_empty is None, str(f_empty))

# ---------------------------------------------------------------------------
# Live world copy: unmet placeholders through masked_in_room, attach_masked_figures & room_preload
# ---------------------------------------------------------------------------
import main  # noqa: E402
import move_engine  # noqa: E402
from db import noble_travel, room_preload  # noqa: E402


def rows(q, p=None):
    res = main.conn.execute(q, p or {})
    out = []
    while res.has_next():
        out.append(res.get_next())
    return out


pid = rows("MATCH (c:Character) WHERE 'Player' IN c.roles RETURN c.id ORDER BY c.id")[0][0]
today = rows("MATCH (g:GameState) RETURN g.current_date")[0][0]
if not isinstance(today, datetime.date):
    today = datetime.date.fromisoformat(str(today)[:10])

# Ensure a real room exists by visiting player's keep (interiors are lazy).
fort_id = noble_travel._fort_of(pid)
keep_rows = rows(
    "MATCH (f:LocationNode {id: $f})-[:CONTAINS]->(s:LocationNode) "
    "WHERE s.type = 'Structure' RETURN s.id, s.name ORDER BY s.id", {"f": fort_id})
keep_id = next((k[0] for k in keep_rows if "Keep" in (k[1] or "")),
               keep_rows[0][0] if keep_rows else None)
if keep_id:
    main.travel_to_room(main.TravelRequest(room_id=keep_id))

rooms = [r[0] for r in rows(
    "MATCH (r:LocationNode) WHERE r.type = 'Room' RETURN r.id ORDER BY r.id LIMIT 10")]
player_room = main.character_locations.get(pid)
target_room = next((r for r in rooms if r != player_room), rooms[0])
elsewhere = next((r for r in rooms if r != target_room), player_room)

ph_ids = [r[0] for r in rows(
    "MATCH (c:Character) WHERE coalesce(c.is_placeholder, false) = true "
    "AND coalesce(c.is_dead, false) = false AND c.id <> $pid "
    "RETURN c.id ORDER BY c.id LIMIT 3", {"pid": pid})]
check("fixture has 3 unminted placeholder characters", len(ph_ids) == 3, str(len(ph_ids)))
if len(ph_ids) < 3:
    print(f"\n{len(PASSED)} passed, {len(FAILED)} failed")
    sys.exit(1)

boy_id, girl_id, maid_id = ph_ids
dob_7 = datetime.date(today.year - 7, today.month, min(today.day, 28))
dob_9 = datetime.date(today.year - 9, today.month, min(today.day, 28))
dob_28 = datetime.date(today.year - 28, today.month, min(today.day, 28))

girl_sheet = json.dumps(phys.roll_physique(girl_id, "Female", 9, []))
maid_sheet = json.dumps(phys.roll_physique(maid_id, "Female", 28, []))

# Clear any existing acquaintance edges with player so all 3 are strictly unmet strangers.
for cid in ph_ids:
    for q in (
        "MATCH (a:Character {id: $pid})-[r:HAS_MET]->(b:Character {id: $cid}) DELETE r",
        "MATCH (a:Character {id: $cid})-[r:HAS_MET]->(b:Character {id: $pid}) DELETE r",
        "MATCH (a:Character {id: $pid})-[r:KNOWS_NAME]->(b:Character {id: $cid}) DELETE r",
    ):
        try:
            main.conn.execute(q, {"pid": pid, "cid": cid})
        except Exception:
            pass

# Configure the 3 placeholders (UPDATE only — safe under Kuzu Law #10).
main.conn.execute(
    "MATCH (c:Character {id: $id}) SET c.dob = $dob, c.gender = 'Male', "
    "c.roles = ['Resident', 'Household'], c.is_noble = false, c.physique = ''",
    {"id": boy_id, "dob": dob_7})
main.conn.execute(
    "MATCH (c:Character {id: $id}) SET c.dob = $dob, c.gender = 'Female', "
    "c.roles = ['Resident', 'Household'], c.is_noble = false, c.physique = $ph",
    {"id": girl_id, "dob": dob_9, "ph": girl_sheet})
main.conn.execute(
    "MATCH (c:Character {id: $id}) SET c.dob = $dob, c.gender = 'Female', "
    "c.roles = ['Resident', 'Household', 'Handmaid'], c.is_noble = false, c.physique = $ph",
    {"id": maid_id, "dob": dob_28, "ph": maid_sheet})

# Isolate target_room to just our 3 placeholders so ROOM_CAP never trims them.
for cid, rm in list(main.character_locations.items()):
    if rm == target_room and cid not in ph_ids and cid != pid:
        move_engine._write_both(cid, elsewhere)
for cid in ph_ids:
    move_engine._write_both(cid, target_room)

# M2: masked_in_room labels
masked = mp.masked_in_room(main.conn, target_room, main.character_locations, limit=16)
by_cid = {m["cid"]: m for m in masked}
check("M2a 7yo un-roled boy placeholder labels as 'A boy', not 'A servant'",
      by_cid.get(boy_id, {}).get("label") == "A boy", str(by_cid.get(boy_id)))
check("M2b 9yo un-roled girl placeholder labels as 'A girl', not 'A servant'",
      by_cid.get(girl_id, {}).get("label") == "A girl", str(by_cid.get(girl_id)))
check("M2c roled adult handmaid placeholder keeps livery label 'A handmaid'",
      by_cid.get(maid_id, {}).get("label") == "A handmaid", str(by_cid.get(maid_id)))

# M3: attach_masked_figures populates child/adult age_bucket & sex
pres = [{"id": m["cid"], "name": m["label"], "met": False} for m in masked]
mp.attach_masked_figures(main.conn, pres, day_ord=today.toordinal())
p_by = {p["id"]: p for p in pres}
check("M3a attach_masked_figures gives empty-sheet 7yo boy child/male figure",
      (p_by[boy_id].get("figure") or {}).get("age_bucket") == "child"
      and (p_by[boy_id].get("figure") or {}).get("sex") == "m",
      str(p_by[boy_id].get("figure")))
check("M3b attach_masked_figures gives 9yo girl child/female figure with height_cm",
      (p_by[girl_id].get("figure") or {}).get("age_bucket") == "child"
      and (p_by[girl_id].get("figure") or {}).get("sex") == "f"
      and isinstance((p_by[girl_id].get("figure") or {}).get("height_cm"), (int, float)),
      str(p_by[girl_id].get("figure")))
check("M3c attach_masked_figures gives adult handmaid adult/female figure",
      (p_by[maid_id].get("figure") or {}).get("age_bucket") == "adult"
      and (p_by[maid_id].get("figure") or {}).get("sex") == "f",
      str(p_by[maid_id].get("figure")))

# M4: room_preload emits real figure & labels for unmet placeholders
room_preload._MEMO.clear()
pre = room_preload.preload_for_room(main.conn, main, pid, target_room, today=today)
pre_by = {e["id"]: e for e in pre}
check("M4a room_preload emits child male figure & 'A boy' for unmet 7yo boy",
      boy_id in pre_by
      and pre_by[boy_id].get("name") == "A boy"
      and (pre_by[boy_id].get("figure") or {}).get("age_bucket") == "child"
      and (pre_by[boy_id].get("figure") or {}).get("sex") == "m",
      str(pre_by.get(boy_id)))
check("M4b room_preload emits child female figure & 'A girl' for unmet 9yo girl",
      girl_id in pre_by
      and pre_by[girl_id].get("name") == "A girl"
      and (pre_by[girl_id].get("figure") or {}).get("age_bucket") == "child"
      and (pre_by[girl_id].get("figure") or {}).get("sex") == "f",
      str(pre_by.get(girl_id)))
check("M4c room_preload emits adult female figure & 'A handmaid' for unmet handmaid",
      maid_id in pre_by
      and pre_by[maid_id].get("name") == "A handmaid"
      and (pre_by[maid_id].get("figure") or {}).get("age_bucket") == "adult"
      and (pre_by[maid_id].get("figure") or {}).get("sex") == "f",
      str(pre_by.get(maid_id)))

print(f"\n{len(PASSED)} passed, {len(FAILED)} failed")
sys.exit(1 if FAILED else 0)
