"""span_events.py — Secret keep-plot hatching and medieval castle-life Span events.

Pure Python, deterministic (CRC32-keyed), zero LLM calls.
Kuzu Law #10: never inserts a node with a NULL STRING column.
"""
from __future__ import annotations

import zlib

from db import ages, drama_engine as de, household_roles as hr, plot_keep, plots, purse

_DARK_TRAITS = frozenset({
    "Ambitious", "Deceitful", "Vengeful", "Callous", "Sadistic",
    "Schemer", "Arbitrary", "Wrathful", "Envious",
})
_SOFT_TRAITS = frozenset({"Honest", "Just", "Forgiving", "Content", "Compassionate", "Loyal"})
_MARTIAL_ROLES = frozenset({"marshal", "knight", "guard_sergeant", "guard", "man_at_arms", "squire", "watchman"})
_rows = hr._rows


def _h01(key: str) -> float:
    return (zlib.crc32(str(key).encode("utf-8")) % 100_000) / 100_000.0


def _hint(key: str, lo: int, hi: int) -> int:
    return int(lo) if hi <= lo else int(lo) + (zlib.crc32(str(key).encode("utf-8")) % (int(hi) - int(lo) + 1))


def _living_courtiers(conn, fort_id: str, lord_id: str) -> list[dict]:
    """Return sorted living adult non-player household courtiers in `fort_id`."""
    if conn is None or not fort_id:
        return []
    res_ids = sorted(set(hr._fort_resident_ids(conn, fort_id)) - {str(lord_id or "")})
    if not res_ids:
        return []
    today = hr._game_date(conn)
    gaoled = plot_keep.gaoled_ids(conn, res_ids, int(today.toordinal()))
    rows = _rows(
        conn,
        "MATCH (c:Character) WHERE c.id IN $ids AND coalesce(c.is_dead, false) = false "
        "RETURN c.id, c.name, c.dob, c.roles, c.visible_traits, c.hidden_traits ORDER BY c.id ASC",
        {"ids": res_ids},
    )
    out = []
    for cid, name, dob, roles, vis, hid in rows:
        s_cid = str(cid)
        if s_cid in gaoled or "Player" in (roles or ()):
            continue
        age = hr._age_on(dob, today)
        if age is None or age < ages.ADULT_AGE:
            continue
        out.append({"cid": s_cid, "name": str(name or s_cid), "roles": list(roles or ()), "traits": set(vis or ()) | set(hid or ())})
    return out


def maybe_hatch_keep_plots(conn, fort_id: str, lord_id: str, days: int, now_min: int) -> list[dict]:
    """Secretly hatch at most 1 keep plot during a Span when a wronged courtier exists.

    Reuses `plot_keep.candidate_targets_for` and `plot_keep.begin_plot`.
    Zero-oracle: never surfaces hatched plots to the chronicle.
    """
    if conn is None or not fort_id or int(days or 0) <= 0:
        return []
    courtiers = _living_courtiers(conn, fort_id, lord_id)
    if not courtiers:
        return []
    cids = [c["cid"] for c in courtiers]
    pool = set(cids) | ({str(lord_id)} if lord_id else set())

    hostile: dict[str, dict[str, int]] = {}
    for a, b, sc in _rows(
        conn,
        "MATCH (a:Character)-[r:OPINION_OF]->(b:Character) WHERE a.id IN $ids "
        "AND coalesce(r.score, 0) <= -35 RETURN a.id, b.id, coalesce(r.score, 0) ORDER BY a.id ASC, b.id ASC",
        {"ids": cids},
    ):
        if str(b) in pool and str(a) != str(b):
            hostile.setdefault(str(a), {})[str(b)] = int(sc or 0)
    for a, b in _rows(
        conn,
        "MATCH (a:Character)-[:IS_RIVAL]-(b:Character) WHERE a.id IN $ids RETURN a.id, b.id ORDER BY a.id ASC, b.id ASC",
        {"ids": cids},
    ):
        if str(b) in pool and str(a) != str(b):
            hostile.setdefault(str(a), {}).setdefault(str(b), -40)

    ranked = []
    for c in courtiers:
        hmap = hostile.get(c["cid"])
        if not hmap or plots.plots_of(conn, c["cid"], roles=("leader",), active_only=True):
            continue
        worst_op = min(hmap.values())
        if (c["traits"] & _SOFT_TRAITS) and not (c["traits"] & _DARK_TRAITS) and worst_op > -60:
            continue
        ranked.append((0 if (lord_id and str(lord_id) in hmap) else 1, worst_op, c["cid"], c, hmap))
    ranked.sort(key=lambda it: (it[0], it[1], it[2]))

    day_key = int(now_min or 0) // 1440
    base_prob = min(0.32, 0.06 + 0.007 * max(1, int(days)))
    for _prio, worst_op, cid, c_obj, hmap in ranked:
        prob = base_prob + (0.12 if (c_obj["traits"] & _DARK_TRAITS) else 0.0) - (0.10 if (c_obj["traits"] & _SOFT_TRAITS) else 0.0) + (0.06 if worst_op <= -60 else 0.0)
        if _h01(f"span_plot|{fort_id}|{cid}|{day_key}|{int(days)}") >= max(0.05, min(0.42, prob)):
            continue
        ctx = {"player_id": str(lord_id or ""), "grudge": sorted(hmap.keys())}
        cands = plot_keep.candidate_targets_for(conn, fort_id, cid, ctx, player_id=str(lord_id or ""))
        if not cands:
            continue
        target_cid = str(cands[0]["cid"])
        res = plot_keep.begin_plot(conn, fort_id, cid, target_cid, int(now_min or 0), ctx=ctx)
        if res.get("ok") and res.get("plot_id"):
            return [{"plot_id": res["plot_id"], "leader_id": cid, "target_id": target_cid, "kind": res.get("kind", ""), "aim": res.get("aim", ""), "secret": True}]
    return []


def _bump_op(conn, frm: str, to: str, delta: int) -> None:
    if frm and to and frm != to and delta:
        de._bump_edge(conn, frm, to, "OPINION_OF", int(delta))


def roll_castle_life_events(conn, fort_id: str, lord_id: str, days: int, now_min: int) -> list[dict]:
    """Roll 0-2 deterministic, bounded medieval castle-life events for a Span."""
    d_int = int(days or 0)
    if conn is None or not fort_id or not lord_id or d_int <= 1:
        return []
    seed = f"span_ev|{fort_id}|{int(now_min or 0) // 1440}|{d_int}"
    p1 = 0.35 if d_int < 7 else (0.55 if d_int < 14 else 0.80)
    count = 1 if _h01(f"{seed}|n1") < p1 else 0
    if count and d_int >= 14 and _h01(f"{seed}|n2") < (0.45 if d_int >= 30 else 0.25):
        count = 2
    if count == 0:
        return []

    courtiers = _living_courtiers(conn, fort_id, lord_id)
    cids = [c["cid"] for c in courtiers]
    op_lord = {
        str(a): int(sc or 0) for a, sc in _rows(
            conn,
            "MATCH (a:Character)-[r:OPINION_OF]->(:Character {id: $l}) WHERE a.id IN $ids "
            "RETURN a.id, coalesce(r.score, 0) ORDER BY a.id ASC",
            {"l": str(lord_id), "ids": cids},
        )
    } if cids else {}

    martial = [c for c in courtiers if plot_keep._role_keys(c["roles"]) & _MARTIAL_ROLES]
    warm = [c for c in courtiers if op_lord.get(c["cid"], 0) >= 20]
    pious_greg = [c for c in courtiers if c["traits"] & {"Gregarious", "Zealous", "Kind", "Content"}]

    pool = ["cellar_windfall", "travelling_minstrel", "spoiled_cask", "tenant_gift", "roof_hearth_repair", "hall_hearth_tale"]
    if martial:
        pool.append("squire_spar")
    if len(courtiers) >= 2:
        pool.append("servants_quarrel")
    if warm and len(courtiers) >= 2:
        pool.append("loyal_praise")

    out: list[dict] = []
    chosen: list[str] = []
    for idx in range(count):
        rem = [k for k in pool if k not in chosen]
        if not rem:
            break
        kind = rem[_hint(f"{seed}|pick|{idx}", 0, len(rem) - 1)]
        chosen.append(kind)
        ek = f"{seed}|{kind}"

        if kind == "cellar_windfall":
            moved = purse.transfer(conn, None, (purse.CHAR, str(lord_id)), _hint(ek, 6, 14), why="cellar_windfall")
            out.append({"kind": kind, "line": f"Surplus salted meat and tallow from the cellar brought {moved}d to your purse.", "delta": {"pence": moved}})
        elif kind == "travelling_minstrel":
            pick = courtiers[:3]
            for c in pick:
                _bump_op(conn, c["cid"], str(lord_id), 2)
            out.append({"kind": kind, "line": "A travelling minstrel played in the hall for two evenings, lifting the household's spirits.", "delta": {"opinion": 2, "count": len(pick)}})
        elif kind == "squire_spar":
            c = martial[_hint(ek, 0, len(martial) - 1)]
            _bump_op(conn, c["cid"], str(lord_id), 3)
            out.append({"kind": kind, "line": f"{c['name']} showed rare promise at the practice pell in the bailey.", "delta": {"opinion": 3, "cid": c["cid"]}})
        elif kind == "servants_quarrel":
            i = _hint(f"{ek}|a", 0, len(courtiers) - 1)
            a, b = courtiers[i], courtiers[(i + 1) % len(courtiers)]
            _bump_op(conn, a["cid"], b["cid"], -3)
            _bump_op(conn, b["cid"], a["cid"], -3)
            out.append({"kind": kind, "line": f"A sharp quarrel flared between {a['name']} and {b['name']} over chores in the buttery.", "delta": {"opinion": -3, "pair": [a["cid"], b["cid"]]}})
        elif kind == "spoiled_cask":
            moved = purse.transfer(conn, (purse.CHAR, str(lord_id)), None, _hint(ek, 5, 10), why="spoiled_cask", partial=True)
            tail = f"; replacing it cost {moved}d." if moved else "."
            out.append({"kind": kind, "line": f"Damp ruined a cask of ale in the cellar{tail}", "delta": {"pence": -moved}})
        elif kind == "loyal_praise":
            speaker = warm[_hint(ek, 0, len(warm) - 1)]
            others = [c for c in courtiers if c["cid"] != speaker["cid"]][:2]
            for c in others:
                _bump_op(conn, c["cid"], str(lord_id), 2)
            out.append({"kind": kind, "line": f"{speaker['name']} spoke warmly of your stewardship before the hearth, steadying the hall.", "delta": {"opinion": 2, "count": len(others)}})
        elif kind == "tenant_gift":
            moved = purse.transfer(conn, None, (purse.CHAR, str(lord_id)), _hint(ek, 5, 12), why="tenant_gift")
            out.append({"kind": kind, "line": f"A grateful tenant reeve brought capons and {moved}d in silver to the gatehouse.", "delta": {"pence": moved}})
        elif kind == "roof_hearth_repair":
            moved = purse.transfer(conn, (purse.CHAR, str(lord_id)), None, _hint(ek, 6, 12), why="roof_hearth_repair", partial=True)
            tail = f" at a cost of {moved}d." if moved else "."
            out.append({"kind": kind, "line": f"Loose slate and a cracked hearthstone in the keep were mended{tail}", "delta": {"pence": -moved}})
        elif kind == "hall_hearth_tale":
            pick = pious_greg[:2]
            for c in pick:
                _bump_op(conn, c["cid"], str(lord_id), 2)
            out.append({"kind": kind, "line": "Old tales and quiet fellowship round the hall hearth kept the household in good humour.", "delta": {"opinion": 2, "count": len(pick)}})
    return out
