"""MILL DRIVE (the machine slice, 2026-11-01): how hard a stamped mill's machinery is being driven RIGHT NOW,
for the client to animate (CONTRACT v2 B). The client re-reads it whenever it re-reads the building payload
(world_api.world_building adds it to `payload.machine`), eases between values, and turns the OUTSIDE wheel or
sails (world/wild/mill.ts) at the same drive; a machine stands still at drive 0 (user decision 5).

    drive(conn, structure_id, kind=None, weather=None, when=None) ->
        {"drive": 0.0..1.7, "drive_reason": "...",                  # the reason is for debugging, never shown
         "sluice": "open" | "shut"}                                 # a watermill
        {"drive": 0.0..1.5, "drive_reason": "...", "reefed": bool}  # a windmill

THE RULES.
  both        0 outside the miller's working hours: the household's night (world_clock.is_night: the season's
              bedtime to rising, the one predicate every schedule asks), never a number of mine.
  watermill   0 under heavy lying snow (weather["lying"] >= 0.6) with the sluice SHUT -- rivers never freeze in the
              renderer (water.ts), so air frost alone does NOT stop it; rain raises it (a spate, up to 1.7, a storm
              all the way); a regional drought (weather.drought_at, the scarcity epic's dry year) lowers it to 0.4;
              otherwise 1.0.
  windmill    from the weather: weather_at's `wind` is a unit DIRECTION (its magnitude is always 1, so it says
              nothing of strength); the breeze is a keyed value per structure and three-hour spell, raised by the
              front's strength (rain, overcast). Becalmed below a threshold: 0, sails reefed. A storm is a gale: 0,
              reefed. Otherwise 0.4 .. 1.5.
  never raises: any failure is {"drive": 0.6, "drive_reason": "fallback"} and one log line.
"""
import json
import math

FALLBACK = {"drive": 0.6, "drive_reason": "fallback"}
SNOW_BOUND = 0.6          # weather["lying"] at which a watermill's sluice is shut (CONTRACT v2 B)
DROUGHT_DRIVE = 0.4
CALM_BELOW = 0.32         # the windmill's breeze under which it is becalmed


def _round(v):
    return round(float(v), 3)


def _harvest_year(date):
    """The harvest year turns in September (finance_engine.harvest_mult)."""
    return date.year if date.month >= 9 else date.year - 1


def _kind_and_xy(conn, structure_id):
    res = conn.execute("MATCH (s:LocationNode {id: $id}) RETURN s.blob, s.x, s.y", {"id": structure_id})
    if not res.has_next():
        return None, None, None
    raw, x, y = res.get_next()
    try:
        blob = json.loads(raw) if raw else {}
    except (TypeError, ValueError):
        blob = {}
    blob = blob if isinstance(blob, dict) else {}
    kind = (blob.get("machine") or {}).get("kind") or (blob.get("landmark_plan") or {}).get("kind")
    return kind, x, y


def _mill_condition(conn, structure_id) -> int:
    if conn is None or not structure_id:
        return 100
    cur, seen, c_blob = str(structure_id), set(), None
    for _ in range(6):
        if cur in seen:
            break
        seen.add(cur)
        res = conn.execute("MATCH (p:LocationNode)-[:CONTAINS]->(l:LocationNode {id: $id}) RETURN p.id, p.type, p.blob ORDER BY p.id LIMIT 1", {"id": cur})
        if not res.has_next():
            break
        pid, ptype, pblob = res.get_next()
        if ptype == "County":
            c_blob = pblob; break
        cur = str(pid)
    try:
        blob = json.loads(c_blob) if isinstance(c_blob, str) and c_blob else (c_blob if isinstance(c_blob, dict) else {})
    except (TypeError, ValueError):
        return 100
    built = ((blob or {}).get("works") or {}).get("built") or {}
    conds = [int(ent["condition"]) for k in ("mill", "ind:mill") for ent in (built.get(k),) if isinstance(ent, dict) and ent.get("condition") is not None]
    return min(conds) if conds else 100

def _apply_decay(out, cond):
    if 0 < cond < 40 and float(out.get("drive") or 0.0) > 0.0:
        out["drive"] = _round(float(out["drive"]) * 0.4)
        out["drive_reason"] = f"{out.get('drive_reason') or 'running'} (disrepair)"
    return out


def drive(conn, structure_id, kind=None, weather=None, when=None):
    """The drive of the mill `structure_id` now (see the module docstring). `weather` (a weather_at entry) and
    `when` ((date, minute of day)) stand in for the live reads: a probe stages a day without forging world state."""
    try:
        return _drive(conn, structure_id, kind, weather, when)
    except Exception as exc:
        print(f"[mill_drive] {structure_id}: fallback drive ({exc})")
        return dict(FALLBACK)


def _drive(conn, structure_id, kind, weather, when):
    import world_clock
    from db import weather as _weather

    k, mx, my = _kind_and_xy(conn, structure_id)
    kind = kind or k
    kind = {"watermill": "Watermill", "windmill": "Windmill"}.get(str(kind).lower(), kind)    # (a blob machine says it in lower case)
    if kind not in ("Watermill", "Windmill"):
        raise ValueError(f"not a mill: {kind!r}")
    cond = _mill_condition(conn, structure_id)
    if cond <= 0:
        return {"drive": 0.0, "drive_reason": "ruined", "sluice": "shut", "reefed": True}
    date, minute = when if when is not None else world_clock.now(conn)
    w = weather if weather is not None else _weather.weather_at(conn, node_id=structure_id)
    w = w if isinstance(w, dict) else {}
    night = world_clock.is_night(int(minute), date)

    if kind == "Watermill":
        out = {"drive": 0.0, "drive_reason": "", "sluice": "open"}
        lying = float(w.get("lying") or 0.0)
        if lying >= SNOW_BOUND:
            out.update(drive_reason=f"snow-bound (lying {lying:.2f})", sluice="shut")
            return out
        if night:
            out["drive_reason"] = "night"
            return out
        d, why = 1.0, "working hours, the race running"
        if w.get("storm") and w.get("sky") != "snow":   # (a snowstorm is not a spate: weather.py marks a heavy snowfall `storm`)
            d, why = 1.7, "storm spate"
        elif w.get("sky") == "rain":
            d = 1.0 + 0.7 * max(0.0, min(1.0, float(w.get("strength") or 0.0)))
            why = f"rain, a spate ({d:.2f})"
        if date is not None and mx is not None and my is not None:
            try:
                if _weather.drought_at(float(mx), float(my), _harvest_year(date)):
                    if not (w.get("storm") and w.get("sky") != "snow"):
                        d, why = min(d, DROUGHT_DRIVE), "drought"
            except Exception as exc:
                print(f"[mill_drive] {structure_id}: drought not read ({exc})")
        out.update(drive=_round(max(0.0, min(1.7, d))), drive_reason=why)
        return _apply_decay(out, cond)

    # the windmill
    out = {"drive": 0.0, "drive_reason": "", "reefed": False}
    if night:
        out["drive_reason"] = "night"
        return out
    if w.get("storm"):
        out.update(drive_reason="gale", reefed=True)
        return out
    day = date.toordinal() if date is not None else 0
    breeze = 0.2 + 0.8 * _weather.h01(f"breeze|{structure_id}|{day}|{int(minute) // 180}")
    if w.get("sky") in ("rain", "overcast", "snow"):
        breeze += 0.6 * max(0.0, min(1.0, float(w.get("strength") or 0.0)))
    if breeze < CALM_BELOW:
        out.update(drive_reason=f"becalmed (breeze {breeze:.2f})", reefed=True)
        return out
    out.update(drive=_round(max(0.0, min(1.5, 0.4 + (breeze - CALM_BELOW) * 1.1))),
               drive_reason=f"wind (breeze {breeze:.2f})")
    return _apply_decay(out, cond)
