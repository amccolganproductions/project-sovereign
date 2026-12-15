"""
dungeon_api.py - the Prisoners window's data (Realm Statecraft 2.4).

GET  /api/dungeon      the lord's prisoners: card data, cell, worth, kin,
                       every fate with `available` + `why_not`, the escapes
                       with their Search chip, the tidings (dungeon.view)
POST /api/dungeon/arrest  {cid, deed_id}: seize a soul who stands in the lord's
                       own hall (dungeon.arrest); 409 + the reason otherwise.
POST /api/dungeon/act {cid, fate, arg}: a fate (release, ransom, execute,
                       sacrifice, concubine, conversion, torture, price,
                       banish, recruit), `cell` / `house_arrest` (the cell
                       chip), `search` (cid = the escape id or the man), or
                       `council` (arg = the fate, arg2 = its argument) to
                       queue the proposal.

The act response is military_act's envelope: {ok, reason?, lines}. Shares
war_api's live connection like statecraft_api.
"""
from typing import Any, Optional

from fastapi import APIRouter, HTTPException
from pydantic import BaseModel

router = APIRouter()


def _live():
    import war_api
    return war_api._conn


class DungeonActBody(BaseModel):
    cid: str = ""
    fate: str
    arg: Optional[Any] = None
    arg2: Optional[Any] = None
    case_id: str = ""      # CASES C6c-1: torture aimed at a case the lord knows


def _enrich_pardon_fields(conn, pid, view):
    """Attach pardonable_staged / pardon_case_id / pardon_label to prisoner & sentenced rows."""
    if not (conn and pid and isinstance(view, dict)):
        return view
    try:
        import cases_api, justice_api
        from db import drama_engine as de, dungeon, punishments as pun
        from db.idle_engine import fort_of_room
        now_min, today = int(de.now_abs(conn)), int(dungeon.today_ord(conn))
        def _pfields(cid):
            info = pun.pardonable_for(conn, pid, cid, now_min=now_min) if cid else None
            return info, {"pardonable_staged": bool(info), "pardon_case_id": info["case"]["id"] if info else "",
                          "pardon_label": cases_api.pardon_label_for(info["prop_kind"]) if info else ""}
        seen = set()
        for p in view.get("prisoners") or []:
            cid = str(p.get("cid") or "")
            seen.add(cid)
            p.update(_pfields(cid)[1])
        spots = set(justice_api._player_counties(pid, conn)[0])
        cands = {cid: (nm or "a prisoner", int(u or 0)) for cid, nm, u in dungeon._rows(
            conn, "MATCH (c:Character) WHERE coalesce(c.gaoled_until_day, 0) > $d AND NOT coalesce(c.is_dead, false) "
                  "RETURN c.id, c.name, c.gaoled_until_day ORDER BY c.gaoled_until_day, c.id", {"d": today})
            if cid and cid != pid and cid not in seen}
        for (cid,) in dungeon._rows(
                conn, "MATCH (e:EventNode) WHERE e.type = $t AND e.state = 'scheduled' "
                      "RETURN DISTINCT e.subject_id ORDER BY e.subject_id", {"t": pun.EXEC_TYPE}):
            if cid and cid != pid and cid not in seen and cid not in cands and pun._alive(conn, cid):
                r = dungeon._one(conn, "MATCH (c:Character {id: $c}) RETURN c.name, coalesce(c.gaoled_until_day, 0)", {"c": cid})
                if r:
                    cands[cid] = (r[0] or "a prisoner", int(r[1] or 0))
        sentenced = []
        for cid, (name, until) in cands.items():
            info, pf = _pfields(cid)
            rrow = dungeon._one(conn, "MATCH (c:Character {id: $c})-[:LOCATED_IN]->(l:LocationNode) "
                                      "RETURN l.id ORDER BY l.id LIMIT 1", {"c": cid}) if (spots and until > today) else None
            loc = rrow[0] if rrow else ""
            in_gaol = bool(loc and (loc in spots or fort_of_room(conn, loc) in spots))
            if in_gaol or (info and info["kind"] == "hang"):
                sentenced.append({"cid": cid, "name": name, "until_day": until,
                                  "line": "condemned, held for the rope" if (info and info["kind"] == "hang") else "", **pf})
        view["sentenced"] = sentenced
    except Exception as exc:
        print(f"[dungeon] pardon enrichment skipped: {exc}")
    return view


@router.get("/api/dungeon")
def dungeon_view():
    from db import dungeon
    conn = _live()
    if conn is None:
        return {"ok": False, "reason": "no world", "prisoners": [],
                "escapes": [], "tidings": [], "sentenced": []}
    try:
        pid = dungeon.player_id(conn)
        return _enrich_pardon_fields(conn, pid, dungeon.view(conn, pid))
    except Exception as exc:
        print(f"[dungeon] view failed: {exc}")
        return {"ok": False, "reason": "the gaoler's book is not to hand",
                "prisoners": [], "escapes": [], "tidings": [], "sentenced": []}


class ArrestBody(BaseModel):
    cid: str = ""
    deed_id: str = ""


@router.post("/api/dungeon/arrest")
def dungeon_arrest(body: ArrestBody):
    """Have a soul who stands in the lord's own hall seized into the cells
    (dungeon.arrest). 409 with the reason when it cannot be done (out of
    reach: lay it before the court). {ok, arrest, ...dungeon.view}."""
    from db import dungeon
    conn = _live()
    pid = dungeon.player_id(conn) if conn is not None else None
    if not pid:
        raise HTTPException(status_code=404, detail="no world")
    cid = (body.cid or "").strip()
    if dungeon._in_parley(cid):
        # the talk is the chip's to leave (main withdraws him); a bare POST
        # would strand him mid-sentence
        raise HTTPException(status_code=409, detail=dungeon.PARLEY_REFUSAL)
    res = dungeon.arrest(conn, pid, cid, deed_id=(body.deed_id or "").strip(),
                         locations=dungeon._live_locations())
    if not res.get("ok"):
        raise HTTPException(status_code=409,
                            detail=res.get("reason") or "cannot arrest")
    try:
        from db import matters
        matters.bump_epoch()
    except Exception as exc:
        print(f"[matters] epoch bump skipped: {exc}")
    return {"ok": True, "arrest": res,
            **_enrich_pardon_fields(conn, pid, dungeon.view(conn, pid))}


@router.post("/api/dungeon/act")
def dungeon_act(body: DungeonActBody):
    from db import dungeon, matter_post as mp
    conn = _live()
    if conn is None:
        return {"ok": False, "reason": "no world", "lines": []}
    try:
        arg = body.arg
        if body.fate == "torture" and (body.case_id or "").strip():
            arg = body.case_id.strip()       # _fate_torture re-checks that the lord knows the case
        pid = dungeon.player_id(conn)
        if pid and body.cid and not mp.face_to_face(conn, pid, body.cid):
            ft, f_arg = dungeon._unpack_fate_arg((body.fate or "").strip(), arg)
            if ft not in ("search", "council"):
                ft = "house_arrest" if ft == "house" else ft
                if (why := ("no such fate" if ft not in dungeon._FATE_FNS else dungeon._why(dungeon.fate_options(conn, pid, body.cid), ft))):
                    return {"ok": False, "reason": why, "error": why, "lines": []}
            if ft != "ransom" and (g := mp.order_gate_env(conn, pid, "prisoner_fate", {"cid": body.cid, "fate": body.fate, "arg": str(f_arg or ""), "arg2": str(body.arg2 or "")})) is not None:
                return g
        res = dungeon.act(conn, {"cid": body.cid, "fate": body.fate,
                                 "arg": arg, "arg2": body.arg2})
    except Exception as exc:
        print(f"[dungeon] act {body.fate} failed: {exc}")
        res = {"ok": False, "reason": "it could not be done", "lines": []}
    if not res.get("ok"):
        res.setdefault("error", res.get("reason") or "")
    else:
        try:
            from db import matters
            matters.bump_epoch()      # a fate settles a prisoner's matter
        except Exception as exc:
            print(f"[matters] epoch bump skipped: {exc}")
    res.setdefault("lines", [])
    return res


class ToggleGuardBody(BaseModel):
    cid: str = ""

class CaptiveActBody(BaseModel):
    action: str = ""
    target_cid: str = ""
    deed_id: str = ""

def _dungeon_call(tag: str, fn, err_res: dict, *, bump_if=None):
    from db import dungeon
    conn = _live()
    pid = dungeon.player_id(conn) if conn is not None else None
    if not pid:
        return {**err_res, "line": "no world", **({"why_not": "no world"} if "why_not" in err_res else {})}
    try:
        res = fn(conn, pid)
    except Exception as exc:
        print(f"[dungeon] {tag} failed: {exc}")
        return {**err_res, "line": "it could not be done", **({"why_not": "it could not be done"} if "why_not" in err_res else {})}
    if res.get("ok") and (bump_if is None or bump_if(res)):
        try:
            from db import matters
            matters.bump_epoch()
        except Exception as exc:
            print(f"[matters] epoch bump skipped: {exc}")
    return res

@router.post("/api/dungeon/parole_overflow")
def dungeon_parole_overflow():
    from db import dungeon
    return _dungeon_call("parole_overflow", lambda c, p: dungeon.parole_overflow(c, p),
                         {"ok": False, "released": 0, "names": []}, bump_if=lambda r: bool(r.get("released")))

@router.post("/api/dungeon/toggle_guard")
def dungeon_toggle_guard(body: ToggleGuardBody):
    from db import dungeon
    return _dungeon_call("toggle_guard", lambda c, p: dungeon.toggle_guard(c, p, (body.cid or "").strip()),
                         {"ok": False, "guarded": False, "guard_upkeep_d": 0, "why_not": ""})

@router.post("/api/dungeon/captive_act")
def dungeon_captive_act(body: CaptiveActBody):
    from db import dungeon_cells
    return _dungeon_call(f"captive_act {body.action}", lambda c, p: dungeon_cells.player_captive_act(
        c, p, (body.action or "").strip(), target_cid=(body.target_cid or "").strip(), deed_id=(body.deed_id or "").strip()),
        {"ok": False, "action": body.action, "escaped": False, "outcome": "blocked", "why_not": ""})
