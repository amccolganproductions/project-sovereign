"""
council_recs.py - the council's PENDING RECOMMENDATIONS (the council sits
without you, D2).

An absent sitting never enacts (bug inbox 10-21: "the council sat and settled
things I never heard"). What the table weighed becomes a RECOMMENDATION here;
the lord seals or refuses it from the docket (db/matters.py overlays it on the
matter's own card; it is a VIEW, never a second card).

Store: finance_state['council_recommendations'][title_id] = {key: rec}, read and
written through finance_engine._load_state/_save_state like every other finance
blob (no node type, so no NULL-string column to corrupt). One rec:

    {"key", "matter_id", "motion": {"kind", "args", "line"},
     "verdict": carried|rejected|tied, "votes": {cid: for|against|abstain},
     "reasons": {cid: str}, "seated": [cid], "mover_id", "chair_id",
     "officer_cid", "ev_id", "sat_abs", "status", "by": llm|mechanical}

status: pending | sealed | refused | retabled | lapsed. Non-pending recs are
kept (a second Seal on the same card finds it dealt with, never done twice) and
trimmed to RESOLVED_KEEP per title.

`delivered` (bug inbox 10-21 eve, "no omniscience"): a rec is born delivered=False and
enters the docket only once word of it has reached the lord (the page's word spoken,
the chair's minutes read, or that word's lapse); a missing key is delivered (old
saves). pending() returns delivered ones only by default; the chair's "already
advised" guard reads ALL pending (delivered_only=False).

API: add / pending / get / resolve / mark_delivered / undelivered. The driver (council_absent) calls add; the
docket (matters) reads pending and resolves.
"""
import json

RESOLVED_KEEP = 40
STATUSES = ("pending", "sealed", "refused", "retabled", "lapsed")
VERDICTS = ("carried", "rejected", "tied")


def _fe():
    from db import finance_engine
    return finance_engine


def _jsafe(rec):
    """A JSON-safe deep copy (dict keys to str, odd values to str)."""
    return json.loads(json.dumps(rec, default=str))


def _norm(rec):
    r = _jsafe(rec)
    mo = r.get("motion") if isinstance(r.get("motion"), dict) else {}
    mo.setdefault("kind", "")
    mo["args"] = mo.get("args") if isinstance(mo.get("args"), dict) else {}
    mo.setdefault("line", "")
    r["motion"] = mo
    r["key"] = str(r.get("key") or r.get("matter_id") or "")
    r["matter_id"] = str(r.get("matter_id") or "")
    r["verdict"] = r.get("verdict") if r.get("verdict") in VERDICTS else "tied"
    for k in ("votes", "reasons"):
        if not isinstance(r.get(k), dict):
            r[k] = {}
    r["seated"] = [str(c) for c in (r.get("seated") or [])]
    for k in ("mover_id", "chair_id", "officer_cid", "ev_id"):
        r[k] = str(r.get(k) or "")
    r["sat_abs"] = int(r.get("sat_abs") or 0)
    r["status"] = r.get("status") if r.get("status") in STATUSES else "pending"
    r["by"] = r.get("by") if r.get("by") in ("llm", "mechanical") else "mechanical"
    return r


def _store(state, title_id, make=False):
    root = state.get("council_recommendations")
    if not isinstance(root, dict):
        if not make:
            return {}
        root = state["council_recommendations"] = {}
    bucket = root.get(title_id)
    if not isinstance(bucket, dict):
        if not make:
            return {}
        bucket = root[title_id] = {}
    return bucket


def _ruler_of_title(conn, title_id):
    if not conn:
        return None
    if title_id:
        try:
            res = conn.execute(
                "MATCH (c:Character)-[:HOLDS_TITLE]->(t:TitleNode {id: $t}) "
                "WHERE coalesce(c.is_dead, false) = false "
                "RETURN c.id ORDER BY c.id LIMIT 1",
                {"t": title_id},
            )
            if res.has_next():
                return res.get_next()[0]
        except Exception:
            pass
    try:
        res = conn.execute(
            "MATCH (c:Character) WHERE 'Player' IN c.roles "
            "RETURN c.id ORDER BY c.id LIMIT 1"
        )
        if res.has_next():
            return res.get_next()[0]
    except Exception:
        pass
    return None


def add(conn, title_id, rec):
    """File a recommendation. IDEMPOTENT BY KEY: a re-run sitting replaces the
    rec of the same key (a pending one for certain; a dealt-with one too - it is
    a fresh sitting's advice). Under regency, the sitting does not wait on the
    child or captive lord's seal: carried motions are enacted immediately as the
    regent's. Returns the stored rec, or None without a key."""
    r = _norm(rec)
    r["status"] = "pending"
    # born unheard (bug inbox 10-21 eve); under a span nothing is sent (the
    # page's word and the chair's letter are both suspended), so it is heard at once
    r["delivered"] = bool(rec.get("delivered")) or _span_suspended()
    if not r["key"] or not title_id:
        return None

    ruler_cid = _ruler_of_title(conn, title_id)
    reg = None
    if ruler_cid:
        try:
            from db import regency
            reg = regency.regent_of(conn, ruler_cid)
        except Exception as exc:
            print(f"[council_recs] regency check skipped: {exc}")
    # THE LORD IS AWAY (visits D2/R5): his stand-in carries out only ROUTINE motions
    # (regency.routine_kind - never a building, tax, hire, treaty, war or marriage). A big
    # one is left exactly as the headless table leaves it: pending advice with the vote on
    # it, which the chair's minutes letter (council_cover.send, stamped with this rec's
    # council:<key>) carries to the lord for his seal. No second letter is made here.
    away_by = None
    if not reg and ruler_cid:
        try:
            from db import regency
            sub = regency.away_stand_in(conn, ruler_cid)
            if sub and regency.routine_kind((r.get("motion") or {}).get("kind")):
                reg = {"regent_cid": sub["cid"], "reason": "away"}
                away_by = sub["cid"]
        except Exception as exc:
            print(f"[council_recs] stand-in check skipped: {exc}")

    # A CAPTIVE lord's regent keeps the ROUTINE stand-in powers only (regency.routine_kind):
    # the lord comes home and rules, so a big matter is advice left for his seal, exactly as
    # for an away lord. A MINOR's regent rules fully (a child cannot come home and rule) -
    # except the EXCLUDED acts, which alienate the crown and wait for his majority.
    waits = False
    if reg and reg.get("regent_cid"):
        _mo0 = r.get("motion") or {}
        if reg.get("reason") == "captive":
            try:
                from db import regency
                if not regency.routine_kind(_mo0.get("kind")):
                    reg = None
            except Exception as exc:
                print(f"[council_recs] captive gate skipped: {exc}")
                reg = None
        elif r["verdict"] == "carried":
            try:
                from db import regency_rule
                waits = regency_rule.excluded_motion(
                    conn, _mo0.get("kind"), _mo0.get("args"))
            except Exception as exc:
                print(f"[council_recs] excluded-act check skipped: {exc}")

    if waits:
        # carried, but one of the EXCLUDED acts: kept as pending advice, NOT on the docket
        # (the child cannot seal it) until his majority (regency_rule.on_majority ->
        # release_waiting). The regent's line for the digest is kept as data.
        r["regent_wait"] = True
        r["delivered"] = False
        try:
            from db import regency_rule
            _mo1 = r.get("motion") or {}
            regency_rule.note_waiting_motion(
                conn, reg["regent_cid"], r["key"],
                _mo1.get("line") or _mo1.get("kind") or r["key"])
        except Exception as exc:
            print(f"[council_recs] waiting motion not noted: {exc}")
    elif reg and reg.get("regent_cid"):
        regent_cid = reg["regent_cid"]
        r["regent_cid"] = regent_cid
        r["decreed_by"] = regent_cid
        r["chair_id"] = regent_cid or r["chair_id"]
        r["delivered"] = True
        mo = r.get("motion") or {}
        spec = {
            "kind": mo.get("kind") or "",
            "args": dict(mo.get("args") or {}),
            "fiscal_key": mo.get("fiscal_key") or "",
        }
        if r["verdict"] == "carried":
            if spec["kind"]:
                try:
                    from db import council_division as cdiv
                    res = cdiv.settle_fiscal_ex(
                        conn, ruler_cid, title_id, spec, True, "council",
                        seated=r["seated"],
                    )
                    if res.get("ok"):
                        r["status"] = "sealed"
                        r["applied"] = True
                    else:
                        r["status"] = "lapsed"
                        r["applied"] = False
                except Exception as exc:
                    print(f"[council_recs] regent enact failed: {exc}")
                    r["status"] = "lapsed"
                    r["applied"] = False
            else:
                try:
                    from db import matters
                    matters.settle_on_agenda(conn, None, r["matter_id"])
                except Exception as exc:
                    print(f"[council_recs] regent agenda settle skipped: {exc}")
                r["status"] = "sealed"
                r["applied"] = True
        elif r["verdict"] == "rejected":
            if spec["kind"]:
                try:
                    from db import council_division as cdiv
                    cdiv.settle_fiscal_ex(
                        conn, ruler_cid, title_id, spec, False, "council",
                        seated=r["seated"],
                    )
                except Exception as exc:
                    print(f"[council_recs] regent reject settle skipped: {exc}")
            r["status"] = "refused"
            r["applied"] = False
        else:
            if spec["kind"]:
                try:
                    from db import matters
                    matters.mark_on_floor(conn, spec, False)
                except Exception:
                    pass
            r["status"] = "retabled"
            r["applied"] = False

    if away_by and r.get("status") in ("sealed", "refused", "lapsed"):
        # kept for the lord's return (regency.tell_return): who decided what, as data
        try:
            from db import regency
            _mo = r.get("motion") or {}
            _what = {"sealed": "carried out", "refused": "refused",
                     "lapsed": "could not be carried out"}[r["status"]]
            regency.record_decision(
                conn, away_by,
                f"the council's motion {_mo.get('line') or _mo.get('kind') or ''} was {_what}")
        except Exception as exc:
            print(f"[council_recs] stand-in decision not kept: {exc}")

    fe = _fe()
    state = fe._load_state(conn)
    if reg and reg.get("regent_cid") and r.get("applied"):
        decs = state.get("decisions")
        if isinstance(decs, list) and decs and isinstance(decs[-1], dict):
            decs[-1]["regent_cid"] = reg["regent_cid"]
            decs[-1]["decreed_by"] = reg["regent_cid"]
    _store(state, title_id, make=True)[r["key"]] = r
    _trim(state, title_id)
    fe._save_state(conn, state)
    _mirror(conn, r)
    _bump()
    if r.get("delivered"):
        _release_matters([r], conn)
    return r


def _span_suspended():
    try:
        from db import needs
        return bool(getattr(needs, "SPAN_SUSPEND", False))
    except Exception:
        return False


def _trim(state, title_id):
    bucket = _store(state, title_id)
    done = [k for k, v in bucket.items() if v.get("status") != "pending"]
    if len(done) > RESOLVED_KEEP:
        for k in done[:-RESOLVED_KEEP]:
            bucket.pop(k, None)


def pending(conn, title_id, delivered_only=True):
    """The pending recs of a title, oldest sitting first. By default only the
    ones whose word has reached the lord (a missing `delivered` = heard: old
    saves); delivered_only=False reads all of them (the chair's guard)."""
    bucket = _store(_fe()._load_state(conn), title_id)
    out = [dict(v) for v in bucket.values() if v.get("status") == "pending"
           and (not delivered_only or (v.get("delivered", True)
                                       and not v.get("regent_wait")))]
    out.sort(key=lambda r: (int(r.get("sat_abs") or 0), r.get("key") or ""))
    return out


def undelivered(conn, title_id):
    """The pending recs whose word has not yet reached the lord."""
    return [r for r in pending(conn, title_id, delivered_only=False)
            if not r.get("delivered", True) and not r.get("regent_wait")]


def mark_delivered(conn, title_id=None, key=None):
    """Word of the council's advice has reached the lord: its pending recs enter
    the docket. title_id None = every title's; key None = every pending rec of
    the title. Idempotent; returns how many were flipped. Never raises."""
    try:
        fe = _fe()
        state = fe._load_state(conn)
        root = state.get("council_recommendations")
        if not isinstance(root, dict):
            return 0
        n = 0
        flipped = []
        for tid, bucket in root.items():
            if title_id and tid != title_id or not isinstance(bucket, dict):
                continue
            for k, v in bucket.items():
                if key is not None and k != str(key):
                    continue
                if isinstance(v, dict) and v.get("status") == "pending" \
                        and not v.get("delivered", True) and not v.get("regent_wait"):
                    v["delivered"] = True
                    flipped.append(v)
                    n += 1
        if n:
            fe._save_state(conn, state)
            _bump()
            _release_matters(flipped, conn)
        return n
    except Exception as exc:
        print(f"[council_recs] mark_delivered skipped: {exc}")
        return 0


def release_waiting(conn):
    """The lord has come of age: the carried motions the regent could not enact (the EXCLUDED
    acts, regency_rule) join his docket as the council's advice. -> how many."""
    try:
        fe = _fe()
        state = fe._load_state(conn)
        root = state.get("council_recommendations")
        if not isinstance(root, dict):
            return 0
        flipped = []
        for bucket in root.values():
            if not isinstance(bucket, dict):
                continue
            for v in bucket.values():
                if isinstance(v, dict) and v.get("regent_wait"):
                    v.pop("regent_wait", None)
                    if v.get("status") == "pending":
                        v["delivered"] = True
                        flipped.append(v)
        if flipped:
            fe._save_state(conn, state)
            _bump()
            _release_matters(flipped, conn)
        return len(flipped)
    except Exception as exc:
        print(f"[council_recs] release_waiting skipped: {exc}")
        return 0


def get(conn, title_id, key):
    """One rec by key, any status; None when there is none."""
    v = _store(_fe()._load_state(conn), title_id).get(str(key))
    return dict(v) if isinstance(v, dict) else None


def resolve(conn, title_id, key, status):
    """Mark a rec sealed / refused / retabled / lapsed. Idempotent: a rec that
    is no longer pending keeps its first status. Returns the rec, or None."""
    if status not in STATUSES or status == "pending":
        return None
    fe = _fe()
    state = fe._load_state(conn)
    v = _store(state, title_id).get(str(key))
    if not isinstance(v, dict):
        return None
    if v.get("status") == "pending":
        v["status"] = status
        fe._save_state(conn, state)
        _mirror(conn, v)
        _bump()
    return dict(v)


def _release_matters(recs, conn=None):
    """The advice reached the lord, so the card it rides on does too: a matter
    still held for its bearer's letter (db/bearer.py) joins his docket with the
    council's recommendation on it. Never raises."""
    try:
        from db import bearer
        if conn is None:
            return
        bearer.release_many(conn, [i for r in recs for i in
                                   (r.get("matter_id"), r.get("key")) if i])
    except Exception as exc:
        print(f"[council_recs] hold release skipped: {exc}")


def _bump():
    try:
        from db import matters
        matters.bump_epoch()
    except Exception as exc:
        print(f"[council_recs] epoch bump skipped: {exc}")


def _mirror(conn, rec):
    """A short summary on the sitting's own resolution (for the account). The
    store is this module; this is best-effort and never raises."""
    ev_id = rec.get("ev_id") or ""
    if not ev_id:
        return
    try:
        res = conn.execute("MATCH (e:EventNode {id: $id}) RETURN e.detail", {"id": ev_id})
        raw = res.get_next()[0] if res.has_next() else ""
        det = json.loads(raw or "{}")
        body = det.get("resolution")
        if not isinstance(body, dict):
            return
        recs = body.get("recommendations")
        if not isinstance(recs, dict):
            recs = body["recommendations"] = {}
        recs[rec["key"]] = {"verdict": rec["verdict"], "status": rec["status"],
                            "line": (rec.get("motion") or {}).get("line", ""),
                            **({"applied": bool(rec.get("applied")),
                                "regent_cid": rec["regent_cid"]}
                               if rec.get("regent_cid") else {})}
        if rec.get("regent_cid"):
            body["decreed_by"] = rec["regent_cid"]
            body["regent_cid"] = rec["regent_cid"]
            for it in body.get("items") or []:
                if isinstance(it, dict) and it.get("matter_id") in (rec.get("matter_id"), rec["key"]):
                    it["applied"] = bool(rec.get("applied"))
        conn.execute("MATCH (e:EventNode {id: $id}) SET e.detail = $d",
                     {"id": ev_id, "d": json.dumps(det)})
    except Exception as exc:
        print(f"[council_recs] sitting resolution not mirrored: {exc}")
