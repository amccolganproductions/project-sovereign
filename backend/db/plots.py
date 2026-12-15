"""The one plot store (Epic C, Phase C1): PlotNode + IN_PLOT + one-store knowledge.

Laws enforced here:
  - One plot store: PlotNode + IN_PLOT holds schemes/plots (and replaces
    EventNode drama_thread rows for feud and poison_plot via drama_engine's
    facade).
  - One knowledge store: whether soul X knows of plot P is derived strictly
    from (X:Character)-[:KNOWS_DEED]->(d:Deed) where d.ref_id == P.id and
    d.kind IN PLOT_DEED_KINDS (not rumour, not disbelieved). No second
    knowledge edge or JSON knower list exists.
  - Kuzu 0.11.3 Law 10 (NEVER NULL STRING): every STRING column carries
    DEFAULT '' in DDL, and every PlotNode create writes all 13 columns
    explicitly with non-None strings.
  - Kuzu Law 1/2/4 & Query Law: no correlated EXISTS{}, no *0.. paths, no
    ANY(), every LIMIT paired with ORDER BY, no lazy DDL inside readers or
    death_engine.kill's open transaction, no pass_memo memo decorator on
    keyword/dict readers, and no module-global _conn handle.
"""
from __future__ import annotations

import json
import zlib

PLOT_DEED_KINDS = ("plot_begun", "conspired", "pledged")

ACTIVE_STATES = frozenset({"brewing", "ripe"})
TERMINAL_STATES = frozenset({"exposed", "abandoned", "failed", "succeeded"})
ALL_STATES = frozenset({
    "brewing", "ripe", "struck", "exposed", "abandoned", "failed", "succeeded",
})

ROLES = frozenset({"leader", "recruit", "supporter"})
_ROLE_ORDER = {"leader": 0, "recruit": 1, "supporter": 2}

FOR_STANCES = frozenset({"approving", "glad", "dutiful"})
AGAINST_STANCES = frozenset({
    "against", "aggrieved", "grieving", "reluctant", "unwilling",
})

DEFAULT_RIPE_DAYS_KEEP = 4
DEFAULT_SECRECY = 80

_SCHEMA_DDL = (
    "CREATE NODE TABLE PlotNode ("
    "id STRING, "
    "kind STRING DEFAULT '', "
    "aim STRING DEFAULT '', "
    "target_id STRING DEFAULT '', "
    "leader_id STRING DEFAULT '', "
    "court_id STRING DEFAULT '', "
    "state STRING DEFAULT '', "
    "started_min INT64 DEFAULT 0, "
    "ripe_min INT64 DEFAULT 0, "
    "last_step_min INT64 DEFAULT 0, "
    "strength INT64 DEFAULT 0, "
    "secrecy INT64 DEFAULT 0, "
    "detail STRING DEFAULT '', "
    "PRIMARY KEY (id))",
    "CREATE REL TABLE IN_PLOT ("
    "FROM Character TO PlotNode, "
    "role STRING DEFAULT '', "
    "job STRING DEFAULT '', "
    "since_min INT64 DEFAULT 0)",
)

_PLOT_COLS = (
    "p.id, coalesce(p.kind, ''), coalesce(p.aim, ''), "
    "coalesce(p.target_id, ''), coalesce(p.leader_id, ''), "
    "coalesce(p.court_id, ''), coalesce(p.state, ''), "
    "coalesce(p.started_min, 0), coalesce(p.ripe_min, 0), "
    "coalesce(p.last_step_min, 0), coalesce(p.strength, 0), "
    "coalesce(p.secrecy, 0), coalesce(p.detail, '{}')"
)

_SCHEMA_SEEN: dict[int, set[str]] = {}


def _rows(conn, query: str, params: dict | None = None) -> list[list]:
    res = conn.execute(query, params or {})
    out = []
    while res.has_next():
        out.append(res.get_next())
    return out


def _one(conn, query: str, params: dict | None = None) -> list | None:
    res = conn.execute(query, params or {})
    return res.get_next() if res.has_next() else None


def _db_key(conn) -> int | None:
    db = getattr(conn, "database", None)
    return id(db) if db is not None else None


def _seen(conn, flag: str) -> bool:
    if conn.__dict__.get(flag):
        return True
    k = _db_key(conn)
    return bool(k is not None and flag in _SCHEMA_SEEN.get(k, ()))


def _mark_seen(conn, flag: str) -> None:
    conn.__dict__[flag] = True
    k = _db_key(conn)
    if k is not None:
        _SCHEMA_SEEN.setdefault(k, set()).add(flag)


def _has_plot_schema(conn) -> bool:
    """ASK, DON'T TRY: read-only catalogue check so missing tables on a raw
    unbooted DB never abort an outer Kuzu transaction."""
    if conn is None:
        return False
    if _seen(conn, "_sov_has_plot_schema"):
        return True
    try:
        names = {
            str(r[0]) for r in _rows(conn, "CALL show_tables() RETURN name, type")
        }
        ok = "PlotNode" in names and "IN_PLOT" in names
    except Exception:
        ok = False
    if ok:
        _mark_seen(conn, "_sov_has_plot_schema")
    return ok


def _has_deed_schema(conn) -> bool:
    if conn is None:
        return False
    if _seen(conn, "_sov_has_plot_deed_schema"):
        return True
    try:
        names = {
            str(r[0]) for r in _rows(conn, "CALL show_tables() RETURN name, type")
        }
        ok = "Deed" in names and "KNOWS_DEED" in names
    except Exception:
        ok = False
    if ok:
        _mark_seen(conn, "_sov_has_plot_deed_schema")
    return ok


def ensure_schema(conn) -> None:
    """Idempotently ensure PlotNode and IN_PLOT exist on `conn` (boot/rebind;
    never call inside an open transaction — Kuzu Law 4)."""
    if conn is None or conn.__dict__.get("_sov_ddl_plots"):
        return
    for stmt in _SCHEMA_DDL:
        try:
            conn.execute(stmt)
        except Exception:
            pass  # table already exists
    conn.__dict__["_sov_ddl_plots"] = True
    conn.__dict__.pop("_sov_has_plot_schema", None)
    k = _db_key(conn)
    if k is not None:
        _SCHEMA_SEEN.pop(k, None)
    try:
        from db import pass_memo
        pass_memo.clear()
    except Exception:
        pass
    _has_plot_schema(conn)


def configure(conn) -> None:
    """Boot alias calling `ensure_schema(conn)`."""
    ensure_schema(conn)


def mint_id(
    kind: str, aim: str, leader_id: str, target_id: str, started_min: int
) -> str:
    """Deterministic 'plt_<8-char-crc32hex>' from
    f'{kind}|{aim}|{leader_id}|{target_id}|{int(started_min)}'."""
    key = (
        f"{kind or ''}|{aim or ''}|{leader_id or ''}|"
        f"{target_id or ''}|{int(started_min or 0)}"
    )
    return f"plt_{zlib.crc32(key.encode('utf-8')) & 0xFFFFFFFF:08x}"


def _parse_detail(raw_detail) -> tuple[str, dict]:
    raw_s = str(raw_detail if raw_detail is not None else "").strip() or "{}"
    try:
        parsed = json.loads(raw_s)
    except Exception:
        parsed = {}
    if not isinstance(parsed, dict):
        parsed = {}
    return raw_s, parsed


def _row_to_plot(row: list) -> dict:
    raw_s, det_obj = _parse_detail(row[12])
    return {
        "id": str(row[0] or ""),
        "kind": str(row[1] or ""),
        "aim": str(row[2] or ""),
        "target_id": str(row[3] or ""),
        "leader_id": str(row[4] or ""),
        "court_id": str(row[5] or ""),
        "state": str(row[6] or ""),
        "started_min": int(row[7] or 0),
        "ripe_min": int(row[8] or 0),
        "last_step_min": int(row[9] or 0),
        "strength": int(row[10] or 0),
        "secrecy": int(row[11] or 0),
        "detail": raw_s,
        "detail_obj": det_obj,
    }


def _serialize_detail(detail: dict | str | None) -> str:
    if detail is None:
        return "{}"
    if isinstance(detail, dict):
        return json.dumps(detail) or "{}"
    if isinstance(detail, str):
        s = detail.strip()
        return s if s else "{}"
    return "{}"


def create_plot(
    conn,
    *,
    kind: str,
    aim: str,
    leader_id: str,
    target_id: str,
    court_id: str,
    started_min: int,
    ripe_min: int = 0,
    strength: int | None = None,
    secrecy: int | None = None,
    detail: dict | str | None = None,
    leader_job: str = "",
    plot_id: str = "",
    state: str = "brewing",
    place_id: str = "",
    record_deed: bool = True,
) -> str | None:
    """Create one PlotNode + leader IN_PLOT edge + (when record_deed=True and
    not an open feud) the leader's secret 'plot_begun' Deed.
    Enforces the one-led-plot rule: if leader_id already leads a plot in
    ACTIVE_STATES (and plot_id does not already exist), returns None.
    If plot_id already exists on PlotNode, returns plot_id idempotently.
    Writes ALL 13 PlotNode columns explicitly with str(... or '') / int(... or 0)
    (never $props map, never NULL strings - Kuzu Law 10)."""
    if conn is None:
        return None
    if not _has_plot_schema(conn):
        ensure_schema(conn)
    kind_s = str(kind or "")
    aim_s = str(aim or "")
    leader_s = str(leader_id or "")
    target_s = str(target_id or "")
    court_s = str(court_id or "")
    state_s = str(state or "brewing")
    if not leader_s or not target_s or state_s not in ALL_STATES:
        return None

    started_i = int(started_min or 0)
    pid = str(plot_id or "") or mint_id(
        kind_s, aim_s, leader_s, target_s, started_i
    )

    existing = _one(
        conn, "MATCH (p:PlotNode {id: $id}) RETURN p.id", {"id": pid}
    )
    if existing:
        return pid

    if state_s in ACTIVE_STATES:
        busy = _one(
            conn,
            "MATCH (p:PlotNode) "
            "WHERE p.leader_id = $l AND p.state IN ['brewing', 'ripe'] "
            "RETURN p.id ORDER BY p.id ASC LIMIT 1",
            {"l": leader_s},
        )
        if busy:
            return None

    ripe_i = int(ripe_min or 0)
    if ripe_i <= 0:
        ripe_i = started_i + DEFAULT_RIPE_DAYS_KEEP * 1440

    if strength is not None:
        strength_i = int(strength)
    else:
        try:
            from db import skills
            strength_i = int(skills.skill_of(conn, leader_s, "intrigue") or 0)
        except Exception:
            strength_i = 0

    if secrecy is not None:
        secrecy_i = max(0, min(100, int(secrecy)))
    else:
        secrecy_i = 0 if aim_s == "feud" else DEFAULT_SECRECY

    detail_s = _serialize_detail(detail)

    conn.execute(
        "CREATE (:PlotNode {id: $id, kind: $kind, aim: $aim, target_id: $target_id, leader_id: $leader_id, court_id: $court_id, state: $state, started_min: $started_min, ripe_min: $ripe_min, last_step_min: $last_step_min, strength: $strength, secrecy: $secrecy, detail: $detail})",
        {
            "id": str(pid or ""),
            "kind": str(kind_s or ""),
            "aim": str(aim_s or ""),
            "target_id": str(target_s or ""),
            "leader_id": str(leader_s or ""),
            "court_id": str(court_s or ""),
            "state": str(state_s or ""),
            "started_min": int(started_i or 0),
            "ripe_min": int(ripe_i or 0),
            "last_step_min": int(started_i or 0),
            "strength": int(strength_i or 0),
            "secrecy": int(secrecy_i or 0),
            "detail": str(detail_s or "{}"),
        },
    )

    conn.execute(
        "MATCH (c:Character {id: $c}), (p:PlotNode {id: $p}) "
        "CREATE (c)-[:IN_PLOT {role: 'leader', job: $job, since_min: $since}]->(p)",
        {
            "c": leader_s,
            "p": pid,
            "job": str(leader_job or ""),
            "since": int(started_i or 0),
        },
    )

    # Opus ruling: an OPEN feud (aim == 'feud', secrecy == 0) is public and
    # must never mint a secret 'plot_begun' conspiracy deed.
    if record_deed and not (aim_s == "feud" and secrecy_i <= 0):
        try:
            from db import deeds
            deeds.record(
                conn,
                "plot_begun",
                leader_s,
                victim_id=target_s,
                place_id=str(place_id or ""),
                fort_id=court_s,
                minute=started_i,
                ref_id=pid,
                deed_id=f"deed_plot_begun_{pid}",
            )
            _has_deed_schema(conn)
        except Exception as exc:
            print(f"[plots] create_plot deed skipped: {exc}")

    return pid


def get_plot(conn, plot_id: str) -> dict | None:
    """Single PlotNode dict with parsed 'detail_obj', or None."""
    if not plot_id or not _has_plot_schema(conn):
        return None
    row = _one(
        conn,
        f"MATCH (p:PlotNode {{id: $id}}) RETURN {_PLOT_COLS}",
        {"id": str(plot_id)},
    )
    return _row_to_plot(row) if row else None


def plots_by_ids(
    conn, plot_ids: list[str] | tuple[str, ...] | set[str]
) -> dict[str, dict]:
    """Batched {plot_id: plot_dict} in ONE query ('WHERE p.id IN $ids')."""
    ids = [str(x) for x in dict.fromkeys(plot_ids or ()) if x]
    if not ids or not _has_plot_schema(conn):
        return {}
    rows = _rows(
        conn,
        f"MATCH (p:PlotNode) WHERE p.id IN $ids RETURN {_PLOT_COLS} ORDER BY p.id ASC",
        {"ids": ids},
    )
    return {str(r[0] or ""): _row_to_plot(r) for r in rows}


def _member_sort_key(m: dict) -> tuple[int, int, str]:
    return (_ROLE_ORDER.get(m["role"], 99), int(m["since_min"] or 0), m["cid"])


def add_member(
    conn,
    plot_id: str,
    cid: str,
    role: str,
    *,
    job: str = "",
    since_min: int = 0,
    place_id: str = "",
    record_deed: bool = True,
) -> bool:
    """Add or upgrade (Character {id: cid})-[:IN_PLOT {role, job, since_min}]->(PlotNode {id: plot_id}).
    Validates role in ROLES and plot exists. No duplicate IN_PLOT edge per (cid, plot_id):
    if edge exists, updates role/job in place; if newly added and record_deed=True:
      - role == 'recruit': records 'conspired' and teaches existing IN_PLOT members.
      - role == 'supporter': records 'pledged' (with plot['leader_id'] in partner_ids,
        a DOER_ROLES role deeds.py knows so the leader is never cast as victim or
        against his own supporter) and teaches plot['leader_id'].
    Also teaches `cid` the plot's 'plot_begun' deed if it exists."""
    pid = str(plot_id or "")
    cid_s = str(cid or "")
    role_s = str(role or "")
    job_s = str(job or "")
    since_i = int(since_min or 0)
    place_s = str(place_id or "")

    if not pid or not cid_s or role_s not in ROLES:
        return False
    plot = get_plot(conn, pid)
    if plot is None:
        return False
    if role_s == "leader" and plot["leader_id"] and plot["leader_id"] != cid_s:
        return False
    if _one(
        conn, "MATCH (c:Character {id: $c}) RETURN c.id", {"c": cid_s}
    ) is None:
        return False

    existing = _one(
        conn,
        "MATCH (c:Character {id: $c})-[r:IN_PLOT]->(p:PlotNode {id: $p}) "
        "RETURN coalesce(r.role, ''), coalesce(r.job, '') "
        "ORDER BY r.role ASC LIMIT 1",
        {"c": cid_s, "p": pid},
    )
    if existing is not None:
        old_role = str(existing[0] or "")
        if old_role == "leader" and role_s != "leader":
            return False
        conn.execute(
            "MATCH (c:Character {id: $c})-[r:IN_PLOT]->(p:PlotNode {id: $p}) "
            "SET r.role = $role, r.job = $job",
            {"c": cid_s, "p": pid, "role": role_s, "job": job_s},
        )
        if not (record_deed and old_role == "supporter" and role_s == "recruit"):
            return True
    else:
        conn.execute(
            "MATCH (c:Character {id: $c}), (p:PlotNode {id: $p}) "
            "CREATE (c)-[:IN_PLOT {role: $role, job: $job, since_min: $since}]->(p)",
            {
                "c": cid_s,
                "p": pid,
                "role": role_s,
                "job": job_s,
                "since": since_i,
            },
        )

    if record_deed:
        try:
            from db import deeds
            leader_s = plot["leader_id"]
            target_s = plot["target_id"]
            court_s = plot["court_id"]
            if role_s == "recruit":
                did = deeds.record(
                    conn,
                    "conspired",
                    leader_s,
                    partner_ids=[cid_s] if cid_s != leader_s else (),
                    victim_id=target_s,
                    place_id=place_s,
                    fort_id=court_s,
                    minute=since_i,
                    ref_id=pid,
                    deed_id=f"deed_conspired_{pid}_{cid_s}",
                )
                _has_deed_schema(conn)
                if did:
                    for m in members_of(conn, pid):
                        mcid = m["cid"]
                        if mcid and mcid not in (cid_s, leader_s):
                            deeds.learn(
                                conn, mcid, did, "told", since_i,
                                feel=False, queue=False,
                                sctx={"preset": {mcid: ("approving", "plotter")}},
                            )
            elif role_s == "supporter":
                partner_ids = (
                    [leader_s] if (leader_s and leader_s != cid_s) else ()
                )
                did = deeds.record(
                    conn,
                    "pledged",
                    cid_s,
                    partner_ids=partner_ids,
                    victim_id=target_s,
                    place_id=place_s,
                    fort_id=court_s,
                    minute=since_i,
                    ref_id=pid,
                    deed_id=f"deed_pledged_{pid}_{cid_s}",
                )
                _has_deed_schema(conn)
                if did and leader_s and leader_s != cid_s:
                    deeds.learn(
                        conn, leader_s, did, "told", since_i, queue=False
                    )

            begun_id = f"deed_plot_begun_{pid}"
            if (
                cid_s != leader_s
                and _has_deed_schema(conn)
                and _one(
                    conn,
                    "MATCH (d:Deed {id: $d}) RETURN d.id",
                    {"d": begun_id},
                )
            ):
                deeds.learn(
                    conn, cid_s, begun_id, "told", since_i,
                    feel=False, queue=False,
                    sctx={"preset": {cid_s: ("approving", "plotter")}},
                )
        except Exception as exc:
            print(f"[plots] add_member deed skipped: {exc}")

    return True


def remove_member(conn, plot_id: str, cid: str) -> bool:
    """Delete IN_PLOT edge between cid and plot_id (refuses if role == 'leader';
    use set_state(..., 'abandoned') to end a leader's plot)."""
    pid = str(plot_id or "")
    cid_s = str(cid or "")
    if not pid or not cid_s or not _has_plot_schema(conn):
        return False
    row = _one(
        conn,
        "MATCH (c:Character {id: $c})-[r:IN_PLOT]->(p:PlotNode {id: $p}) "
        "RETURN coalesce(r.role, ''), coalesce(p.leader_id, '') "
        "ORDER BY r.role ASC LIMIT 1",
        {"c": cid_s, "p": pid},
    )
    if row is None:
        return False
    if str(row[0] or "") == "leader" or str(row[1] or "") == cid_s:
        return False
    conn.execute(
        "MATCH (c:Character {id: $c})-[r:IN_PLOT]->(p:PlotNode {id: $p}) "
        "WHERE coalesce(r.role, '') <> 'leader' "
        "DELETE r",
        {"c": cid_s, "p": pid},
    )
    return True


def members_of(conn, plot_id: str) -> list[dict]:
    """[{'cid', 'role', 'job', 'since_min'}] for plot_id, ordered by
    leader first, then recruit, then supporter, then since_min ASC, cid ASC."""
    pid = str(plot_id or "")
    if not pid or not _has_plot_schema(conn):
        return []
    rows = _rows(
        conn,
        "MATCH (c:Character)-[r:IN_PLOT]->(p:PlotNode {id: $p}) "
        "RETURN c.id, coalesce(r.role, ''), coalesce(r.job, ''), "
        "coalesce(r.since_min, 0) "
        "ORDER BY c.id ASC",
        {"p": pid},
    )
    out = [
        {
            "cid": str(r[0] or ""),
            "role": str(r[1] or ""),
            "job": str(r[2] or ""),
            "since_min": int(r[3] or 0),
        }
        for r in rows
    ]
    out.sort(key=_member_sort_key)
    return out


def members_bulk(
    conn, plot_ids: list[str] | tuple[str, ...] | set[str]
) -> dict[str, list[dict]]:
    """Batched {plot_id: [member_dict, ...]} in ONE query ('WHERE p.id IN $ids')."""
    ids = [str(x) for x in dict.fromkeys(plot_ids or ()) if x]
    if not ids or not _has_plot_schema(conn):
        return {}
    out: dict[str, list[dict]] = {pid: [] for pid in ids}
    rows = _rows(
        conn,
        "MATCH (c:Character)-[r:IN_PLOT]->(p:PlotNode) "
        "WHERE p.id IN $ids "
        "RETURN p.id, c.id, coalesce(r.role, ''), coalesce(r.job, ''), "
        "coalesce(r.since_min, 0) "
        "ORDER BY p.id ASC, c.id ASC",
        {"ids": ids},
    )
    for r in rows:
        pid = str(r[0] or "")
        out.setdefault(pid, []).append({
            "cid": str(r[1] or ""),
            "role": str(r[2] or ""),
            "job": str(r[3] or ""),
            "since_min": int(r[4] or 0),
        })
    for lst in out.values():
        lst.sort(key=_member_sort_key)
    return out


def plots_of(
    conn,
    cid: str,
    *,
    roles: tuple[str, ...] = (),
    active_only: bool = True,
) -> list[dict]:
    """All plots where cid has an IN_PLOT edge (filtered by roles if given, and
    p.state IN ['brewing', 'ripe'] when active_only=True), each dict carrying
    'my_role' and 'my_job', ordered by p.started_min DESC, p.id ASC."""
    cid_s = str(cid or "")
    if not cid_s or not _has_plot_schema(conn):
        return []
    role_list = [str(x) for x in (roles or ()) if x]
    if active_only and role_list:
        rows = _rows(
            conn,
            f"MATCH (c:Character {{id: $c}})-[r:IN_PLOT]->(p:PlotNode) "
            f"WHERE p.state IN ['brewing', 'ripe'] AND r.role IN $roles "
            f"RETURN {_PLOT_COLS}, coalesce(r.role, ''), coalesce(r.job, '') "
            f"ORDER BY p.started_min DESC, p.id ASC",
            {"c": cid_s, "roles": role_list},
        )
    elif active_only:
        rows = _rows(
            conn,
            f"MATCH (c:Character {{id: $c}})-[r:IN_PLOT]->(p:PlotNode) "
            f"WHERE p.state IN ['brewing', 'ripe'] "
            f"RETURN {_PLOT_COLS}, coalesce(r.role, ''), coalesce(r.job, '') "
            f"ORDER BY p.started_min DESC, p.id ASC",
            {"c": cid_s},
        )
    elif role_list:
        rows = _rows(
            conn,
            f"MATCH (c:Character {{id: $c}})-[r:IN_PLOT]->(p:PlotNode) "
            f"WHERE r.role IN $roles "
            f"RETURN {_PLOT_COLS}, coalesce(r.role, ''), coalesce(r.job, '') "
            f"ORDER BY p.started_min DESC, p.id ASC",
            {"c": cid_s, "roles": role_list},
        )
    else:
        rows = _rows(
            conn,
            f"MATCH (c:Character {{id: $c}})-[r:IN_PLOT]->(p:PlotNode) "
            f"RETURN {_PLOT_COLS}, coalesce(r.role, ''), coalesce(r.job, '') "
            f"ORDER BY p.started_min DESC, p.id ASC",
            {"c": cid_s},
        )
    out = []
    for r in rows:
        d = _row_to_plot(r[:13])
        d["my_role"] = str(r[13] or "")
        d["my_job"] = str(r[14] or "")
        out.append(d)
    return out


def plots_at_court(
    conn, court_id: str, *, include_ended: bool = False
) -> list[dict]:
    """ONE query for all PlotNodes with p.court_id = $c (filtered to
    p.state IN ['brewing', 'ripe'] unless include_ended=True), ordered by
    p.started_min ASC, p.id ASC."""
    court_s = str(court_id or "")
    if not court_s or not _has_plot_schema(conn):
        return []
    if include_ended:
        rows = _rows(
            conn,
            f"MATCH (p:PlotNode) WHERE p.court_id = $c "
            f"RETURN {_PLOT_COLS} ORDER BY p.started_min ASC, p.id ASC",
            {"c": court_s},
        )
    else:
        rows = _rows(
            conn,
            f"MATCH (p:PlotNode) "
            f"WHERE p.court_id = $c AND p.state IN ['brewing', 'ripe'] "
            f"RETURN {_PLOT_COLS} ORDER BY p.started_min ASC, p.id ASC",
            {"c": court_s},
        )
    return [_row_to_plot(r) for r in rows]


def plots_targeting(
    conn,
    target_id: str,
    *,
    kind: str = "",
    aim: str = "",
    active_only: bool = True,
) -> list[dict]:
    """ONE query for PlotNodes with p.target_id = $t (optional kind/aim filter),
    ordered by p.started_min DESC, p.id ASC."""
    target_s = str(target_id or "")
    if not target_s or not _has_plot_schema(conn):
        return []
    params = {
        "t": target_s,
        "kind": str(kind or ""),
        "aim": str(aim or ""),
    }
    if active_only:
        rows = _rows(
            conn,
            f"MATCH (p:PlotNode) "
            f"WHERE p.target_id = $t "
            f"AND p.state IN ['brewing', 'ripe'] "
            f"AND ($kind = '' OR p.kind = $kind) "
            f"AND ($aim = '' OR p.aim = $aim) "
            f"RETURN {_PLOT_COLS} ORDER BY p.started_min DESC, p.id ASC",
            params,
        )
    else:
        rows = _rows(
            conn,
            f"MATCH (p:PlotNode) "
            f"WHERE p.target_id = $t "
            f"AND ($kind = '' OR p.kind = $kind) "
            f"AND ($aim = '' OR p.aim = $aim) "
            f"RETURN {_PLOT_COLS} ORDER BY p.started_min DESC, p.id ASC",
            params,
        )
    return [_row_to_plot(r) for r in rows]


def stance_bucket(raw_stance: str, my_role: str = "") -> str:
    """Map IN_PLOT role + KNOWS_DEED.stance to 'for' | 'against' | 'neutral'.
    If my_role in ('leader', 'recruit', 'supporter') or raw_stance in FOR_STANCES -> 'for'.
    If raw_stance in AGAINST_STANCES -> 'against'. Else -> 'neutral'."""
    role_s = str(my_role or "")
    raw_s = str(raw_stance or "")
    if role_s in ROLES or raw_s in FOR_STANCES:
        return "for"
    if raw_s in AGAINST_STANCES:
        return "against"
    return "neutral"


def _query_known_plot_deeds(conn, cid_s: str) -> list[tuple[str, str, str, str, str, int]]:
    from db import deeds
    has_st = deeds.has_stance_cols(conn)
    has_wd = deeds.has_word_cols(conn)
    if has_st and has_wd:
        rows = _rows(
            conn,
            "MATCH (c:Character {id: $c})-[kd:KNOWS_DEED]->(d:Deed) "
            "WHERE d.kind IN ['plot_begun', 'conspired', 'pledged'] "
            "AND coalesce(d.ref_id, '') <> '' "
            "AND NOT coalesce(d.rumour, false) "
            "RETURN d.id, d.ref_id, coalesce(kd.via, ''), "
            "coalesce(kd.belief, ''), coalesce(kd.stance, ''), "
            "coalesce(kd.minute, 0) "
            "ORDER BY kd.minute ASC, d.id ASC",
            {"c": cid_s},
        )
        return [
            (
                str(r[0] or ""),
                str(r[1] or ""),
                str(r[2] or ""),
                str(r[3] or ""),
                str(r[4] or ""),
                int(r[5] or 0),
            )
            for r in rows
        ]
    if has_st:
        rows = _rows(
            conn,
            "MATCH (c:Character {id: $c})-[kd:KNOWS_DEED]->(d:Deed) "
            "WHERE d.kind IN ['plot_begun', 'conspired', 'pledged'] "
            "AND coalesce(d.ref_id, '') <> '' "
            "RETURN d.id, d.ref_id, coalesce(kd.via, ''), "
            "coalesce(kd.stance, ''), coalesce(kd.minute, 0) "
            "ORDER BY kd.minute ASC, d.id ASC",
            {"c": cid_s},
        )
        return [
            (
                str(r[0] or ""),
                str(r[1] or ""),
                str(r[2] or ""),
                "",
                str(r[3] or ""),
                int(r[4] or 0),
            )
            for r in rows
        ]
    rows = _rows(
        conn,
        "MATCH (c:Character {id: $c})-[kd:KNOWS_DEED]->(d:Deed) "
        "WHERE d.kind IN ['plot_begun', 'conspired', 'pledged'] "
        "AND coalesce(d.ref_id, '') <> '' "
        "RETURN d.id, d.ref_id, coalesce(kd.via, ''), coalesce(kd.minute, 0) "
        "ORDER BY kd.minute ASC, d.id ASC",
        {"c": cid_s},
    )
    return [
        (
            str(r[0] or ""),
            str(r[1] or ""),
            str(r[2] or ""),
            "",
            "",
            int(r[3] or 0),
        )
        for r in rows
    ]


def plots_known_by(
    conn,
    cid: str,
    *,
    active_only: bool = True,
    include_led: bool = False,
) -> list[dict]:
    """Derive plots cid KNOWS OF strictly from KNOWS_DEED on Deeds where
    d.kind IN ['plot_begun', 'conspired', 'pledged'] AND d.ref_id <> '' AND
    NOT coalesce(d.rumour, false), filtering out deeds where
    deeds.belief_of(via, belief) == 'disbelieved'.
    Batched in at most 3 flat queries (1 when empty).
    Excludes plots where p.leader_id == cid unless include_led=True.
    Returns list of dicts ordered by latest heard_min DESC, p.id ASC."""
    cid_s = str(cid or "")
    if not cid_s or not _has_plot_schema(conn) or not _has_deed_schema(conn):
        return []

    from db import deeds
    deed_rows = _query_known_plot_deeds(conn, cid_s)
    if not deed_rows:
        return []

    by_pid: dict[str, dict] = {}
    for did, pid, via, belief, st, kmin in deed_rows:
        if not pid or deeds.belief_of(via, belief) == "disbelieved":
            continue
        rec = by_pid.get(pid)
        if rec is None:
            rec = {
                "heard_min": kmin,
                "deed_ids": [],
                "best_non_neutral": "",
                "latest_non_empty": "",
            }
            by_pid[pid] = rec
        elif kmin > rec["heard_min"]:
            rec["heard_min"] = kmin
        if did and did not in rec["deed_ids"]:
            rec["deed_ids"].append(did)
        if st:
            rec["latest_non_empty"] = st
            if st != "neutral":
                rec["best_non_neutral"] = st

    if not by_pid:
        return []

    pids = sorted(by_pid)
    if active_only:
        plot_rows = _rows(
            conn,
            f"MATCH (p:PlotNode) "
            f"WHERE p.id IN $pids AND p.state IN ['brewing', 'ripe'] "
            f"RETURN {_PLOT_COLS} ORDER BY p.id ASC",
            {"pids": pids},
        )
    else:
        plot_rows = _rows(
            conn,
            f"MATCH (p:PlotNode) "
            f"WHERE p.id IN $pids "
            f"RETURN {_PLOT_COLS} ORDER BY p.id ASC",
            {"pids": pids},
        )

    plots = []
    for r in plot_rows:
        p = _row_to_plot(r)
        if not include_led and p["leader_id"] == cid_s:
            continue
        plots.append(p)
    if not plots:
        return []

    kept_pids = [p["id"] for p in plots]
    edge_rows = _rows(
        conn,
        "MATCH (c:Character {id: $c})-[r:IN_PLOT]->(p:PlotNode) "
        "WHERE p.id IN $pids "
        "RETURN p.id, coalesce(r.role, ''), coalesce(r.job, '') "
        "ORDER BY p.id ASC",
        {"c": cid_s, "pids": kept_pids},
    )
    my_edges = {
        str(r[0] or ""): (str(r[1] or ""), str(r[2] or "")) for r in edge_rows
    }

    out = []
    for p in plots:
        pid = p["id"]
        info = by_pid[pid]
        my_role, my_job = my_edges.get(pid, ("", ""))
        if not my_role and p["leader_id"] == cid_s:
            my_role = "leader"
        raw_stance = info["best_non_neutral"] or info["latest_non_empty"] or ""
        stance = stance_bucket(raw_stance, my_role)
        would_be = bool(
            my_role == "" and cid_s != p["target_id"] and stance == "for"
        )
        out.append({
            **p,
            "my_role": my_role,
            "my_job": my_job,
            "raw_stance": raw_stance,
            "stance": stance,
            "heard_min": int(info["heard_min"]),
            "deed_ids": list(info["deed_ids"]),
            "would_be_supporter": would_be,
        })

    out.sort(key=lambda item: (-int(item["heard_min"]), item["id"]))
    return out


def would_be_supporters(conn, plot_id: str) -> list[str]:
    """Living non-member knowers of plot_id's deeds (excluding target_id) whose
    effective KNOWS_DEED stance maps to 'for' ('approving' / 'glad' / 'dutiful'),
    in ONE batched IN_PLOT query + ONE batched KNOWS_DEED query (set difference
    in Python, never correlated EXISTS{} - Kuzu Law 1). Ordered by cid ASC.
    NO AUTO-JOIN: returns candidate cids only."""
    pid = str(plot_id or "")
    if not pid or not _has_plot_schema(conn) or not _has_deed_schema(conn):
        return []

    mem_rows = _rows(
        conn,
        "MATCH (p:PlotNode {id: $pid}) "
        "OPTIONAL MATCH (m:Character)-[:IN_PLOT]->(p) "
        "RETURN coalesce(p.target_id, ''), coalesce(p.leader_id, ''), "
        "coalesce(m.id, '') "
        "ORDER BY m.id ASC",
        {"pid": pid},
    )
    if not mem_rows:
        return []

    target_id = str(mem_rows[0][0] or "")
    leader_id = str(mem_rows[0][1] or "")
    excluded = {target_id, leader_id}
    for r in mem_rows:
        mcid = str(r[2] or "")
        if mcid:
            excluded.add(mcid)
    excluded.discard("")

    from db import deeds
    has_st = deeds.has_stance_cols(conn)
    if not has_st:
        return []
    if deeds.has_word_cols(conn):
        kd_rows = _rows(
            conn,
            "MATCH (k:Character)-[kd:KNOWS_DEED]->(d:Deed) "
            "WHERE d.ref_id = $pid "
            "AND d.kind IN ['plot_begun', 'conspired', 'pledged'] "
            "AND NOT coalesce(d.rumour, false) "
            "AND NOT coalesce(k.is_dead, false) "
            "RETURN k.id, coalesce(kd.via, ''), coalesce(kd.belief, ''), "
            "coalesce(kd.stance, ''), coalesce(kd.minute, 0), d.id "
            "ORDER BY k.id ASC, kd.minute ASC, d.id ASC",
            {"pid": pid},
        )
    else:
        kd_rows = [
            [r[0], r[1], "", r[2], r[3], r[4]]
            for r in _rows(
                conn,
                "MATCH (k:Character)-[kd:KNOWS_DEED]->(d:Deed) "
                "WHERE d.ref_id = $pid "
                "AND d.kind IN ['plot_begun', 'conspired', 'pledged'] "
                "AND NOT coalesce(k.is_dead, false) "
                "RETURN k.id, coalesce(kd.via, ''), coalesce(kd.stance, ''), "
                "coalesce(kd.minute, 0), d.id "
                "ORDER BY k.id ASC, kd.minute ASC, d.id ASC",
                {"pid": pid},
            )
        ]

    by_cid: dict[str, tuple[str, str]] = {}
    for r in kd_rows:
        k_cid = str(r[0] or "")
        if not k_cid or k_cid in excluded:
            continue
        via = str(r[1] or "")
        belief = str(r[2] or "")
        if deeds.belief_of(via, belief) == "disbelieved":
            continue
        st = str(r[3] or "")
        best_nn, latest_ne = by_cid.get(k_cid, ("", ""))
        if st:
            latest_ne = st
            if st != "neutral":
                best_nn = st
        by_cid[k_cid] = (best_nn, latest_ne)

    cands = [
        k_cid
        for k_cid, (best_nn, latest_ne) in by_cid.items()
        if stance_bucket(best_nn or latest_ne or "", "") == "for"
    ]
    cands.sort()
    return cands


def set_state(
    conn, plot_id: str, new_state: str, *, now_min: int = 0
) -> bool:
    """Validate new_state in ALL_STATES; SET p.state = $s (and p.last_step_min = $m
    when now_min > 0)."""
    pid = str(plot_id or "")
    s = str(new_state or "")
    if not pid or s not in ALL_STATES or not _has_plot_schema(conn):
        return False
    if _one(
        conn, "MATCH (p:PlotNode {id: $id}) RETURN p.id", {"id": pid}
    ) is None:
        return False
    now_i = int(now_min or 0)
    if now_i > 0:
        conn.execute(
            "MATCH (p:PlotNode {id: $id}) "
            "SET p.state = $s, p.last_step_min = $m",
            {"id": pid, "s": s, "m": now_i},
        )
    else:
        conn.execute(
            "MATCH (p:PlotNode {id: $id}) SET p.state = $s",
            {"id": pid, "s": s},
        )
    return True


def save_detail(conn, plot_id: str, detail_obj: dict) -> None:
    """SET p.detail = json.dumps(detail_obj or {})."""
    pid = str(plot_id or "")
    if not pid or not _has_plot_schema(conn):
        return
    payload = json.dumps(detail_obj or {}) or "{}"
    conn.execute(
        "MATCH (p:PlotNode {id: $id}) SET p.detail = $d",
        {"id": pid, "d": str(payload)},
    )


def step_plot(
    conn,
    plot_id: str,
    step_min: int,
    *,
    strength: int | None = None,
    secrecy: int | None = None,
) -> None:
    """Update p.last_step_min = int(step_min) (and optional strength/secrecy);
    if plot is 'brewing' and plot['ripe_min'] > 0 and int(step_min) >= plot['ripe_min'],
    transitions p.state to 'ripe'."""
    pid = str(plot_id or "")
    if not pid or not _has_plot_schema(conn):
        return
    row = _one(
        conn,
        "MATCH (p:PlotNode {id: $id}) "
        "RETURN coalesce(p.state, ''), coalesce(p.ripe_min, 0), "
        "coalesce(p.strength, 0), coalesce(p.secrecy, 0)",
        {"id": pid},
    )
    if row is None:
        return
    cur_state = str(row[0] or "")
    ripe_i = int(row[1] or 0)
    step_i = int(step_min or 0)
    next_state = (
        "ripe"
        if (cur_state == "brewing" and ripe_i > 0 and step_i >= ripe_i)
        else cur_state
    )
    next_strength = int(row[2] or 0) if strength is None else int(strength)
    next_secrecy = (
        int(row[3] or 0) if secrecy is None else max(0, min(100, int(secrecy)))
    )
    conn.execute(
        "MATCH (p:PlotNode {id: $id}) "
        "SET p.last_step_min = $m, p.state = $s, p.strength = $str, p.secrecy = $sec",
        {
            "id": pid,
            "m": step_i,
            "s": next_state,
            "str": next_strength,
            "sec": next_secrecy,
        },
    )


def _is_player(conn, cid_s: str) -> bool:
    if not cid_s:
        return False
    row = _one(
        conn,
        "MATCH (c:Character {id: $c}) RETURN 'Player' IN c.roles",
        {"c": cid_s},
    )
    return bool(row and row[0])


def _already_knows_plot(conn, cid_s: str, pid: str) -> bool:
    """True if cid_s already holds a reacting, non-disbelieved KNOWS_DEED edge
    on any non-rumour plot secret deed ('plot_begun', 'conspired', 'pledged')
    with d.ref_id = pid."""
    if not cid_s or not pid or not _has_deed_schema(conn):
        return False
    from db import deeds
    if deeds.has_word_cols(conn):
        rows = _rows(
            conn,
            "MATCH (c:Character {id: $c})-[kd:KNOWS_DEED]->(d:Deed) "
            "WHERE d.ref_id = $pid "
            "AND d.kind IN ['plot_begun', 'conspired', 'pledged'] "
            "AND NOT coalesce(d.rumour, false) "
            "RETURN coalesce(kd.via, ''), coalesce(kd.belief, '')",
            {"c": cid_s, "pid": pid},
        )
        return any(
            str(r[0] or "") in deeds.REACT_VIAS
            and deeds.belief_of(str(r[0] or ""), str(r[1] or "")) != "disbelieved"
            for r in rows
        )
    rows = _rows(
        conn,
        "MATCH (c:Character {id: $c})-[kd:KNOWS_DEED]->(d:Deed) "
        "WHERE d.ref_id = $pid "
        "AND d.kind IN ['plot_begun', 'conspired', 'pledged'] "
        "RETURN coalesce(kd.via, '')",
        {"c": cid_s, "pid": pid},
    )
    return any(str(r[0] or "") in deeds.REACT_VIAS for r in rows)


def record_informed(
    conn,
    plot_id: str,
    informer_cid: str,
    recipient_cid: str,
    *,
    minute: int = 0,
    place_id: str = "",
    teach_recipient: bool | None = None,
    reported_deed_id: str = "",
) -> str | None:
    """Record the 'informed' deed when informer_cid reports plot_id to
    recipient_cid (usually target_id or the lord).
    Speed-of-Word ruling: when recipient_cid is the Player and teach_recipient
    is not explicitly True, the 'informed' deed is minted without teleporting
    KNOWS_DEED onto the player before bearer/letter delivery."""
    pid = str(plot_id or "")
    inf_s = str(informer_cid or "")
    rec_s = str(recipient_cid or "")
    if not pid or not inf_s:
        return None
    plot = get_plot(conn, pid)
    if plot is None:
        return None

    from db import deeds
    leader_s = plot["leader_id"]
    if not leader_s or inf_s == leader_s:
        return None
    target_s = plot["target_id"]
    min_i = int(minute or 0)
    victim_s = leader_s
    extra_roles = {
        m["cid"]: "victim"
        for m in members_of(conn, pid)
        if m["cid"] and m["cid"] not in (inf_s, victim_s)
    }
    # Ring compartmentalisation (plan.md): reporting a supporter's 'pledged'
    # deed exposes the supporter alone - never the leader or the other
    # members - and teaches that pledge, not the ring's 'plot_begun'.
    reported = deeds.get(conn, reported_deed_id) if reported_deed_id else None
    pledge_only = bool(reported and reported.get("kind") == "pledged")
    if pledge_only:
        outer = exposed_doers_of_deed(conn, reported)
        victim_s = next((c for c in outer if c != inf_s), "")
        if not victim_s:
            return None
        extra_roles = {}
    elif reported and (reported.get("kind") or "") in PLOT_DEED_KINDS:
        # a reported 'conspired' / 'plot_begun' deed exposes the people IT
        # names, not every member of the ring behind it
        outer = [c for c in exposed_doers_of_deed(conn, reported) if c != inf_s]
        if outer:
            victim_s = leader_s if leader_s in outer else outer[0]
            extra_roles = {c: "victim" for c in outer if c != victim_s}
    bens = [target_s] if (target_s and target_s != inf_s) else []

    did = deeds.record(
        conn,
        "informed",
        inf_s,
        victim_id=victim_s,
        roles=extra_roles,
        beneficiary_ids=bens,
        ref_id=pid,
        fort_id=plot["court_id"],
        place_id=str(place_id or ""),
        minute=min_i,
        deed_id=f"deed_informed_{pid}_{inf_s}",
    )
    _has_deed_schema(conn)
    if not did:
        return None

    do_teach = (
        (bool(rec_s) and not _is_player(conn, rec_s))
        if teach_recipient is None
        else (bool(rec_s) and bool(teach_recipient))
    )
    if do_teach and rec_s != inf_s:
        already_knew_plot = _already_knows_plot(conn, rec_s, pid)
        begun_id = (str(reported["id"]) if pledge_only
                    else f"deed_plot_begun_{pid}")
        plot_deed_row = _one(
            conn, "MATCH (d:Deed {id: $d}) RETURN d.id", {"d": begun_id}
        )
        if plot_deed_row is None:
            plot_deed_row = _one(
                conn,
                "MATCH (d:Deed) "
                "WHERE d.ref_id = $pid "
                "AND d.kind IN ['plot_begun', 'conspired', 'pledged'] "
                "RETURN d.id ORDER BY d.minute ASC, d.id ASC LIMIT 1",
                {"pid": pid},
            )
        if plot_deed_row and plot_deed_row[0]:
            deeds.learn(
                conn,
                rec_s,
                str(plot_deed_row[0]),
                "told",
                min_i,
                feel=not already_knew_plot,
                queue=False,
            )
        deeds.learn(conn, rec_s, did, "told", min_i, queue=False)

    return did


def on_character_death(conn, cid: str, death_min: int = 0) -> list[str]:
    """Called from death_engine.kill():
    1. Any PlotNode in ACTIVE_STATES where leader_id == cid or target_id == cid
       is set to state='abandoned' (returns their plot_ids so scheduled
       drama_beats with thread_id IN abandoned_ids can be marked 'stale').
    2. Deletes (c:Character {id: $c})-[r:IN_PLOT]->(p:PlotNode) where p.state IN
       ['brewing', 'ripe'] and r.role IN ['recruit', 'supporter'].
    Transaction-safe: NEVER executes DDL and NEVER rewrites p.detail."""
    cid_s = str(cid or "")
    if not cid_s or conn is None:
        return []
    try:
        if not _has_plot_schema(conn):
            return []
        rows = _rows(
            conn,
            "MATCH (p:PlotNode) "
            "WHERE p.state IN ['brewing', 'ripe'] "
            "AND (p.leader_id = $c OR p.target_id = $c) "
            "RETURN p.id ORDER BY p.id ASC",
            {"c": cid_s},
        )
        abandoned_ids = [str(r[0] or "") for r in rows if r and r[0]]
        if abandoned_ids:
            dmin = int(death_min or 0)
            if dmin > 0:
                conn.execute(
                    "MATCH (p:PlotNode) WHERE p.id IN $ids "
                    "SET p.state = 'abandoned', p.last_step_min = $m",
                    {"ids": abandoned_ids, "m": dmin},
                )
            else:
                conn.execute(
                    "MATCH (p:PlotNode) WHERE p.id IN $ids "
                    "SET p.state = 'abandoned'",
                    {"ids": abandoned_ids},
                )
        conn.execute(
            "MATCH (c:Character {id: $c})-[r:IN_PLOT]->(p:PlotNode) "
            "WHERE p.state IN ['brewing', 'ripe'] "
            "AND r.role IN ['recruit', 'supporter'] "
            "DELETE r",
            {"c": cid_s},
        )
        return abandoned_ids
    except Exception as exc:
        print(f"[plots] on_character_death skipped: {exc}")
        return []


# ---------------------------------------------------------------------------
# C3: the lord's counterplay - the helpers Parts 2-4 call
# ---------------------------------------------------------------------------

# Outer ring first: a spymaster's sweep finds the supporter's pledge before the
# recruit's pact before the leader's own beginning (ring compartmentalisation).
_RING = {"pledged": 0, "conspired": 1, "plot_begun": 2}


def _stale_plot_beats(conn, plot_id: str) -> None:
    """Stale the scheduled drama beats of a plot that has ended (the same
    UPDATE death_engine.kill runs for an abandoned plot)."""
    if not plot_id:
        return
    conn.execute(
        "MATCH (e:EventNode) WHERE e.type = 'drama_beat' "
        "AND e.state = 'scheduled' AND e.thread_id = $pid "
        "SET e.state = 'stale'",
        {"pid": str(plot_id)},
    )


def _expose_plot(conn, plot: dict, det: dict, minute: int) -> None:
    """The plot is out: secrecy 0, state 'exposed', its beats stale."""
    save_detail(conn, plot["id"], det)
    step_plot(conn, plot["id"], int(minute), secrecy=0)
    set_state(conn, plot["id"], "exposed", now_min=int(minute))
    _stale_plot_beats(conn, plot["id"])


def exposed_doers_of_deed(
    conn, deed: dict | None, cast: list[tuple[str, str]] | None = None
) -> list[str]:
    """Who a plot deed exposes when it is uncovered, confronted or pressed.
    A 'pledged' deed exposes only its actor (the supporter) - never the
    partner, who is the ringleader. Any other plot deed: actor and partner."""
    if not deed:
        return []
    if cast is None:
        from db import deeds
        cast = deeds.cast_of(conn, deed)
    roles = ("actor",) if (deed.get("kind") or "") == "pledged" else (
        "actor", "partner")
    return list(dict.fromkeys(c for c, r in cast if c and r in roles))


def exposed_cast(deed: dict | None, cast: list[tuple[str, str]]) -> list[tuple[str, str]]:
    """`cast` as the world may be told it: a 'pledged' deed's hidden partner
    (the ringleader) is dropped - names and doers spread from it never carry
    him (ring compartmentalisation). Any other deed: unchanged."""
    if (deed or {}).get("kind") == "pledged":
        return [(c, r) for c, r in cast if r != "partner"]
    return list(cast)


def undiscovered_plot_deeds(
    conn, ruler_cid: str, court_id: str = "", *, exclude_member_cid: str = ""
) -> list[dict]:
    """Active secret plots against `ruler_cid` (or his close kin) or at
    `court_id` whose plot deeds the ruler does not yet know:
    [{"plot": plot_dict, "members": [member_dict], "deed_ids": [deed_id]}],
    each plot's deed_ids outer ring first (pledged, conspired, plot_begun).
    A plot `exclude_member_cid` belongs to is never returned (a traitorous
    investigator uncovers nothing of his own ring), nor one the ruler leads.
    Reads only; nothing is taught."""
    if not ruler_cid or not _has_plot_schema(conn) or not _has_deed_schema(conn):
        return []
    from db import kin
    targets = sorted(kin.close_kin(conn, ruler_cid))
    rows = _rows(
        conn,
        f"MATCH (p:PlotNode) WHERE p.state IN ['brewing', 'ripe'] "
        f"AND coalesce(p.secrecy, 0) > 0 "
        f"AND (p.court_id = $court OR p.target_id IN $targets) "
        f"RETURN {_PLOT_COLS} ORDER BY p.id ASC",
        {"court": str(court_id or ""), "targets": targets},
    )
    plot_list = [p for p in (_row_to_plot(r) for r in rows)
                 if p["leader_id"] != ruler_cid]
    if not plot_list:
        return []
    members_map = members_bulk(conn, [p["id"] for p in plot_list])
    kept = []
    for p in plot_list:
        mem = members_map.get(p["id"], [])
        if exclude_member_cid and any(m["cid"] == exclude_member_cid for m in mem):
            continue
        kept.append((p, mem))
    if not kept:
        return []
    deed_rows = _rows(
        conn,
        "MATCH (d:Deed) WHERE d.ref_id IN $pids "
        "AND d.kind IN ['plot_begun', 'conspired', 'pledged'] "
        "AND NOT coalesce(d.rumour, false) "
        "RETURN d.id, d.kind, d.ref_id, coalesce(d.minute, 0) "
        "ORDER BY d.minute ASC, d.id ASC",
        {"pids": [p["id"] for p, _m in kept]},
    )
    if not deed_rows:
        return []
    already = {
        str(r[0]) for r in _rows(
            conn,
            "MATCH (:Character {id: $c})-[:KNOWS_DEED]->(d:Deed) "
            "WHERE d.id IN $dids RETURN d.id ORDER BY d.id",
            {"c": ruler_cid, "dids": [str(r[0]) for r in deed_rows]},
        )
    }
    by_plot: dict[str, list[tuple]] = {}
    for did, kind, pid, minute in deed_rows:
        if str(did) in already:
            continue
        by_plot.setdefault(str(pid), []).append(
            (_RING.get(str(kind), 9), int(minute or 0), str(did)))
    out = []
    for p, mem in kept:
        found = sorted(by_plot.get(p["id"], []))
        if found:
            out.append({"plot": p, "members": mem,
                        "deed_ids": [d for _k, _m, d in found]})
    return out


def on_plot_deed_confronted(
    conn, deed_id: str, accuser_cid: str, target_cid: str, verdict: str,
    *, minute: int = 0,
) -> dict:
    """The lord confronted `target_cid` over a plot deed; `verdict` is the
    soul's own committed answer: 'admit', 'deny' or 'put_to'. Returns
    {"changed": bool, "plot_id", "state", "exposed_leader": bool} (just
    {"changed": False} when the deed is no live plot deed). Works on C1 and
    C2 plots alike (nothing here reads detail['c2_plot'])."""
    from db import deeds
    deed = deeds.get(conn, deed_id) if deed_id else None
    if (not deed or deed.get("rumour")
            or (deed.get("kind") or "") not in PLOT_DEED_KINDS
            or not (deed.get("ref_id") or "")):
        return {"changed": False}
    plot = get_plot(conn, deed["ref_id"])
    if not plot or plot["state"] not in ACTIVE_STATES:
        return {"changed": False}
    pid, now_i = plot["id"], int(minute or 0)
    role = next((m["role"] for m in members_of(conn, pid)
                 if m["cid"] == target_cid), "")
    det = dict(plot["detail_obj"])
    det["alerted_min"] = now_i
    conf = det.setdefault("confronted_cids", [])
    if target_cid not in conf:
        conf.append(target_cid)
    if verdict in ("put_to", "deny"):
        # 'put_to' (the chip) only alerts the ring: the soul's own answer on
        # the same turn ('deny' or 'admit') carries the secrecy cost, once.
        if verdict == "deny":
            step_plot(conn, pid, now_i, secrecy=max(0, plot["secrecy"] - 10))
        save_detail(conn, pid, det)
        return {"changed": True, "plot_id": pid, "state": plot["state"],
                "exposed_leader": False}
    if verdict != "admit":
        save_detail(conn, pid, det)
        return {"changed": False}
    if target_cid == plot["leader_id"] or role == "leader":
        det["exposed_by"] = f"confessed:{target_cid}"
        _expose_plot(conn, plot, det, now_i)
        return {"changed": True, "plot_id": pid, "state": "exposed",
                "exposed_leader": True}
    remove_member(conn, pid, target_cid)
    if role == "recruit":
        # a recruit knows the ring: he gives the lord the leader's beginning
        begun_id = f"deed_plot_begun_{pid}"
        if deeds.get(conn, begun_id):
            deeds.learn(conn, accuser_cid, begun_id, "confessed", now_i,
                        source=target_cid, belief="certain", queue=False)
    new_sec = max(0, plot["secrecy"] - (30 if role == "recruit" else 15))
    if new_sec == 0:
        det["exposed_by"] = f"confessed:{target_cid}"
        _expose_plot(conn, plot, det, now_i)
    else:
        save_detail(conn, pid, det)
        step_plot(conn, pid, now_i, secrecy=new_sec)
    return {"changed": True, "plot_id": pid,
            "state": "exposed" if new_sec == 0 else plot["state"],
            "exposed_leader": role == "recruit"}


def on_plot_deed_pressed(
    conn, deed_id: str, accuser_cid: str, accused_cid: str, case_id: str,
    *, minute: int = 0,
) -> bool:
    """deeds.press hook: a plot deed was brought to court against
    `accused_cid`. The leader accused: the plot is out. A member accused: he
    leaves the ring and the plot's secrecy falls. True when a live plot moved."""
    from db import deeds
    deed = deeds.get(conn, deed_id) if deed_id else None
    if (not deed or deed.get("rumour")
            or (deed.get("kind") or "") not in PLOT_DEED_KINDS
            or not (deed.get("ref_id") or "")):
        return False
    plot = get_plot(conn, deed["ref_id"])
    if not plot or plot["state"] not in ACTIVE_STATES:
        return False
    now_i = int(minute or 0)
    det = dict(plot["detail_obj"])
    if accused_cid == plot["leader_id"]:
        det["exposed_case"] = str(case_id or "")
        _expose_plot(conn, plot, det, now_i)
        return True
    remove_member(conn, plot["id"], accused_cid)
    charged = det.setdefault("charged_members", [])
    if accused_cid not in charged:
        charged.append(accused_cid)
    save_detail(conn, plot["id"], det)
    step_plot(conn, plot["id"], now_i, secrecy=max(0, plot["secrecy"] - 25))
    return True


def on_member_imprisoned(
    conn, cid: str, captor_cid: str = "", *, cause: str = "", minute: int = 0,
) -> list[str]:
    """A plotter was gaoled (dungeon.capture). His plots: a leader's ends
    ('exposed' when the cause is treason, else 'abandoned'); a recruit or
    supporter simply leaves the ring. Returns the affected plot ids."""
    if not cid or not _has_plot_schema(conn):
        return []
    rows = _rows(
        conn,
        "MATCH (c:Character {id: $c})-[r:IN_PLOT]->(p:PlotNode) "
        "WHERE p.state IN ['brewing', 'ripe'] "
        "RETURN p.id, coalesce(r.role, ''), coalesce(p.leader_id, '') "
        "ORDER BY p.id ASC",
        {"c": cid},
    )
    out = []
    for pid, role, leader_id in rows:
        pid = str(pid)
        if role == "leader" or leader_id == cid:
            set_state(conn, pid, "exposed" if cause == "treason" else "abandoned",
                      now_min=int(minute or 0))
            _stale_plot_beats(conn, pid)
        elif role in ("recruit", "supporter"):
            remove_member(conn, pid, cid)
        else:
            continue
        out.append(pid)
    return out
