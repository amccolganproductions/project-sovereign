"""
war_declare — the lord's declaration of war by letter (military options, E).

The composer's vocabulary, the council's hearing gate and the sealing of the
instrument. Nothing here is a new RULE of war: the terms a letter may state
are the catalogue's own attacker ops, the engine applies the cause's terms at a
yield or a win, and the WarNode that war_engine.player_declare writes IS the
ultimatum (the letter is only its vehicle — the M5 law: legal state first,
the letter best-effort after).

The hearing: a cause is declared only once the council has HEARD it —
carried at the table or decreed by the lord (finance_sweep.apply_decision
marks it through mark_heard). A border matter needs no hearing. The record
lives in war_state["heard"] as {"<cb>|<def_top>": "carried"|"decreed"}.

The player's body is his OWN words, never generated here; with none, the
letter carries the terms as fixed lines (narration, not a soul's voice).
"""
import json

from db import war_catalog
from db import war_engine as we

# A cause that needs no hearing: the border is always the marshal's business.
NO_HEARING_CBS = ("cb_border_raid", "border_raid")

BODY_MAX = 600

WIN_LINE = "It is won when their banners break or their seat falls."

_PCT_WORDS = {0.25: "a quarter", 0.20: "a fifth", 0.15: "a seventh",
              0.5: "half", 0.10: "a tenth"}

_LABELS = {
    "transfer_title": "the county itself",
    "transfer_de_facto": "their oath as my vassal",
    "depose_to_heir": "their seat, given to their heir",
    "convert_state_religion": "their faith",
}


def _label(term):
    op = term.get("op", "")
    if op == "gold_pct":
        share = _PCT_WORDS.get(round(float(term.get("pct") or 0), 2), "a share")
        return f"{share} of their chest"
    return _LABELS.get(op) or op.replace("_", " ")


def allowed_terms(cb_id):
    """[{"op", "label"}]: the cause's own attacker-side peace ops. Prisoners
    are always freed at any peace, so that op is not a demand to state."""
    try:
        cb = war_catalog.get(cb_id)
    except KeyError:
        return []
    out, seen = [], set()
    for t in (cb.get("terms") or {}).get("attacker") or []:
        op = t.get("op", "")
        if not op or op == "release_prisoners" or op in seen:
            continue
        seen.add(op)
        out.append({"op": op, "label": _label(t)})
    return out


# --- the hearing -----------------------------------------------------------

def claim_key(cb_id, def_top):
    return f"{cb_id}|{def_top}"


def heard_state(conn):
    h = we._load_state(conn).get("heard")
    return {str(k): str(v) for k, v in h.items()} if isinstance(h, dict) else {}


def mark_heard(conn, cb_id, def_top, how):
    how = "decreed" if how == "decreed" else "carried"
    st = we._load_state(conn)
    h = st.get("heard")
    if not isinstance(h, dict):
        h = {}
    h[claim_key(cb_id, def_top)] = how
    st["heard"] = h
    we._save_state(conn, st)
    return how


def is_heard(conn, cb_id, def_top):
    if cb_id in NO_HEARING_CBS:
        return True
    return claim_key(cb_id, def_top) in heard_state(conn)


# --- the composer ----------------------------------------------------------

def _cause(conn, cb_id, def_top):
    lc = we.lawful_causes(conn)
    return next((c for c in lc.get("causes") or []
                 if c["cb"] == cb_id and c["def_top"] == def_top), None)


def compose(conn, cb_id, def_top):
    cause = _cause(conn, cb_id, def_top)
    if not cause:
        return {"ok": False, "reason": "no such lawful cause stands today"}
    return {"ok": True, "cb": cb_id, "def_top": def_top,
            "line": cause.get("line", ""),
            "counsel": cause.get("counsel", ""),
            "private": bool(cause.get("private")),
            "heard": is_heard(conn, cb_id, def_top),
            "needs_hearing": cb_id not in NO_HEARING_CBS,
            "terms": allowed_terms(cb_id),
            "win": WIN_LINE,
            "body_max": BODY_MAX}


# --- the seal --------------------------------------------------------------

def _terms_lines(cb_id, term_ops):
    by_op = {t["op"]: t["label"] for t in allowed_terms(cb_id)}
    return [f"I require of you: {by_op[op]}." for op in term_ops if op in by_op]


def _mint_letter(conn, cb_id, def_top, war_id, term_ops, body, today):
    """The sealed vehicle, best-effort: the war stands whether or not it lands."""
    try:
        from db import post_engine as pe
        pid, _top, _kind = we._player_war_title(conn)
        ruler = we.WarContext(conn, today).ruler_of(def_top)
        if not pid or not ruler:
            return None
        row = we._one(conn, "MATCH (w:WarNode {id: $id}) RETURN w.detail",
                      {"id": war_id})
        det = we._det(row[0]) if row else {}
        text = "\n".join([s for s in [(body or "").strip()] if s]
                         + _terms_lines(cb_id, term_ops))
        if not text:
            text = "Know that we are at war with you."
        lid = pe.create_letter(conn, pid, ruler, text, intent="news",
                               signed=True, origin="instrument")
        if not lid:
            return None
        r = we._one(conn, "MATCH (i:ItemNode {id: $id}) RETURN i.blob", {"id": lid})
        blob = json.loads(r[0]) if r and r[0] else {}
        blob.update({"seal": "player", "war_ref": war_id,
                     "instrument": "declaration",
                     "due_day": int(det.get("delivery_day") or today)})
        conn.execute("MATCH (i:ItemNode {id: $id}) SET i.blob = $b",
                     {"id": lid, "b": json.dumps(blob)})
        return lid
    except Exception as exc:
        print(f"[war] declaration letter skipped (the war stands): {exc}")
        return None


def declare(conn, cb_id, def_top, term_ops=None, body="", day_ord=None):
    term_ops = [str(t) for t in (term_ops or [])]
    body = body or ""
    if len(body) > BODY_MAX:
        return {"ok": False, "reason": "the letter runs too long"}
    if not _cause(conn, cb_id, def_top):
        return {"ok": False, "reason": "no such lawful cause stands today"}
    if not is_heard(conn, cb_id, def_top):
        return {"ok": False, "reason": "the council has not heard this cause"}
    ok_ops = {t["op"] for t in allowed_terms(cb_id)}
    if any(op not in ok_ops for op in term_ops):
        return {"ok": False, "reason": "the cause allows no such demand"}
    if day_ord is None:
        row = we._one(conn, "MATCH (g:GameState) RETURN g.current_date")
        day_ord = row[0].toordinal() if row and row[0] else 0
    res = we.player_declare(conn, cb_id, def_top, terms=term_ops or None)
    if not res.get("ok"):
        return res
    lid = _mint_letter(conn, cb_id, def_top, res.get("war_id"), term_ops, body,
                       day_ord)
    return {"ok": True, "reason": "", "war_id": res.get("war_id"),
            "lines": list(res.get("lines") or []), "letter": lid or ""}
