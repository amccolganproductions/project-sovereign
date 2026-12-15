"""
offers.py — Unified offer dispatcher and kind map (Knights epic, P5a).

Public entry points:
  eligible_for(conn, player_id, target_id, channel=None, today=None) -> list[dict]
      Returns the eligible offer rows (`ok == True`) for `(player_id, target_id)`,
      each enriched with `label` and `detail`. Excludes `'knighting'` when
      `channel == 'letter'` (knighting requires the candidate before you).

  make(conn, player_id, target_id, kind, detail=None, channel="parley", day=None) -> dict
      Single entry point for making any of the 9 offer kinds across parley,
      letter, and Military book channels. Checks `offer_eligibility.one` first,
      enforces the letter channel guard on `'knighting'`, and dispatches by
      lazy import to `knights_make`, `contracts`, or `offers_statecraft`.
"""
import json
import uuid

from db import offer_eligibility as oe

# The ONE mapping between UI/eligibility offer kinds and contracts.py kinds (P5a).
OFFER_TO_CONTRACT_KIND = {
    "concubine": "concubinage",
    "fostering": "fosterage",
    "household_service": "service",
    "proposal": "proposal",
    "conversion": "conversion",       # CONVERSION V3: 'Ask them to take your faith' (db/conversion.py)
    "take_vows": "take_vows",         # OI-4680: urge a soul into religious vows
    "amends": "amends",               # OI-767 / OI-4680: offer restitution / amends for a wrong
}

CONTRACT_TO_OFFER_KIND = {
    "concubinage": "concubine",
    "fosterage": "fostering",
    "service": "household_service",
    "proposal": "proposal",
    "betrothal": "proposal",
    "conversion": "conversion",
    "take_vows": "take_vows",
    "amends": "amends",
}

KIND_MAP = dict(OFFER_TO_CONTRACT_KIND)

STATECRAFT_KINDS = ("fealty", "peace_terms", "ransom", "faith_petition",
                    "end_marriage", "put_aside_concubine", "ask_khul")

OFFER_LABELS = {
    "knighting": "Dub a Knight",
    "concubine": "Take as Concubine",
    "household_service": "Offer a post",
    "fostering": "Arrange Fosterage",
    "proposal": "Propose Marriage",
    "fealty": "Demand Fealty",
    "peace_terms": "Offer Peace Terms",
    "faith_petition": "Petition the Church",
    "ransom": "Demand Ransom",
    # marriage under strain P4: the player's own doors (db/marriage_player.py)
    "end_marriage": "End the Marriage",
    "put_aside_concubine": "Put Her Aside",
    "ask_khul": "Ask Leave for Khul'",
    "conversion": "Ask Them to Take Your Faith",
    "take_vows": "Urge to Take Vows",
    "amends": "Offer Amends",
}

VALID_CHANNELS = ("parley", "letter", "military")


def label_for(kind, detail=None):
    """Human-readable label for an offer kind and its detail dict."""
    k = oe.canonical_kind(kind)
    det = detail if isinstance(detail, dict) else {}
    if k == "fostering":
        direction = det.get("direction")
        if direction == "take":
            return "Take as Ward"
        if direction == "send":
            return "Send Child to Foster"
    if k == "ask_khul" and det.get("direct"):
        return "End the Marriage by Khul'"       # she is her own head: there is none to ask
    return OFFER_LABELS.get(k, k.replace("_", " ").title())


def eligible_for(conn, player_id, target_id, channel=None, today=None):
    """Return eligible offer dicts (`ok == True`) with `label` and `detail`."""
    ch = str(channel or "").strip().lower()
    if ch in ("talk", "present"):
        ch = "parley"
    rows = oe.eligible(conn, player_id, target_id, today=today)
    out = []
    for r in rows:
        if not r.get("ok"):
            # a divorce decree the herald has not cried yet: the chip stays, DISABLED, with its reason
            # (bf1103b-D) - the one refusal that is shown rather than dropped
            if r.get("kind") == "end_marriage" and (r.get("detail") or {}).get("decree_pending"):
                out.append({"kind": "end_marriage", "ok": False, "reason": r.get("reason") or "",
                            "label": label_for("end_marriage", r.get("detail")),
                            "detail": dict(r.get("detail") or {})})
            continue
        k = r["kind"]
        if ch == "letter" and k == "knighting":
            continue
        det = dict(r.get("detail") or {})
        out.append({
            "kind": k,
            "ok": True,
            "reason": "",
            "label": label_for(k, det),
            "detail": det,
        })
    from db import religious_vows as rv
    for extra_k in ("take_vows", "amends"):
        chk = rv.offer_check(conn, player_id, target_id, extra_k)
        if chk.get("ok"):
            out.append({"kind": extra_k, "ok": True, "reason": "", "label": label_for(extra_k, chk["detail"]), "detail": chk["detail"]})
    return out


def _norm_channel(channel):
    ch = str(channel or "parley").strip().lower()
    if ch in ("talk", "present"):
        return "parley"
    return ch


def _dispatch_knighting(conn, player_id, target_id, elig_det, detail, today_date, today_ord):
    det = dict(detail or {})
    day_ord = int(det.get("day_ord") or (today_ord + 1))
    hour = int(det.get("hour") if det.get("hour") is not None else 12)
    guest_ids = list(det.get("guest_ids") or [])

    try:
        from db import knights_make
        res = knights_make.schedule_ceremony(
            conn, player_id, target_id, day_ord, hour, guest_ids
        )
        if not isinstance(res, dict):
            res = {"ok": bool(res)}
        if not res.get("ok", True):
            return {
                "ok": False,
                "status": "refused",
                "kind": "knighting",
                "reason": res.get("reason") or res.get("error") or "could not schedule ceremony",
                "lines": list(res.get("lines") or []),
            }
        out = dict(res)
        out.update({"ok": True, "status": "scheduled", "kind": "knighting"})
        out.setdefault("lines", [])
        return out
    except ImportError:
        pass

    # Fallback when knights_make.py is in another worktree during isolated probing:
    # mint the scheduled EventNode (with every string column populated per Kuzu law 10).
    from db import household_roles, knights
    fort_id = household_roles.fort_of(conn, player_id) or knights.seat_fort_of(conn, player_id) or ""
    keep_id = knights.keep_of_fort(conn, fort_id) if fort_id else ""
    room_id = keep_id or fort_id or ""
    ev_id = f"knt_{uuid.uuid4().hex[:12]}"
    abs_min = int(day_ord) * 1440 + max(0, min(23, hour)) * 60
    ev_det = {
        "lord_id": player_id,
        "candidate_id": target_id,
        "day_ord": int(day_ord),
        "hour": int(hour),
        "guest_ids": guest_ids,
    }
    conn.execute(
        "CREATE (e:EventNode {id: $id, description: $descr, "
        "type: 'knighting', fort_id: $fort, room_id: $room, "
        "room_name: 'Great Hall', subject_id: $cand, target_id: $lord, "
        "thread_id: '', template_key: 'knighting', state: 'scheduled', "
        "juiciness: 0, is_public: true, abs_minute: $at, duration_min: 60, "
        "created_date: $today, rumor_t0: -1, detail: $detail})",
        {
            "id": ev_id,
            "descr": "A dubbing of a knight.",
            "fort": fort_id,
            "room": room_id,
            "cand": target_id,
            "lord": player_id,
            "at": abs_min,
            "today": today_date,
            "detail": json.dumps(ev_det),
        },
    )
    return {
        "ok": True,
        "status": "scheduled",
        "kind": "knighting",
        "event_id": ev_id,
        "day_ord": int(day_ord),
        "hour": int(hour),
        "guest_ids": guest_ids,
        "lines": ["The dubbing is set down upon the calendar."],
    }


def _call_new_contract(conn, proposer, counterparty, ours, theirs, day_ord, eta, contract_kind, c_detail):
    from db import contracts
    try:
        c = contracts.new_contract(
            conn, proposer, counterparty, ours, theirs, day_ord,
            eta=eta, kind=contract_kind, detail=c_detail,
        )
    except TypeError:
        c = contracts.new_contract(
            conn, proposer, counterparty, ours, theirs, day_ord, eta=eta
        )
    c["kind"] = contract_kind
    c["detail"] = dict(c_detail or {})
    return c


def _dispatch_contract(conn, player_id, target_id, kind, elig_det, detail, channel, today_date, today_ord):
    from db import (
        contracts,
        diplomacy as dp,
        household_roles,
        kin,
        lieges,
        matches,
        religion_mechanics as rm,
    )

    contract_kind = OFFER_TO_CONTRACT_KIND[kind]
    det = dict(detail or {})
    via = "letter" if channel == "letter" else "present"

    if kind == "household_service":
        elig_roles = list(elig_det.get("roles") or [])
        elig_posts = {p["post_key"]: p for p in (elig_det.get("posts") or []) if p.get("post_key")}
        post = None
        pk = det.get("post")
        if isinstance(pk, dict):
            pk = pk.get("post_key")
        if not pk and det.get("role") in household_roles.COURT_STAFF_POSTS:
            pk = "staff:" + household_roles.COURT_STAFF_POSTS[det["role"]][0]
        if pk:
            post = elig_posts.get(pk)
            if post is None:
                return {
                    "ok": False,
                    "status": "refused",
                    "kind": kind,
                    "reason": "that post is not open to them",
                    "lines": [],
                }
            role = post["role"]
        else:
            role = det.get("role") or (elig_roles[0] if elig_roles else "")
            if not role or (elig_roles and role not in elig_roles):
                return {
                    "ok": False,
                    "status": "refused",
                    "kind": kind,
                    "reason": "that household role is not open to them",
                    "lines": [],
                }
        ours = player_id
        theirs = target_id
        r_cid = lieges.ruler_of_subject(conn, target_id)
        parents = [
            p for p in sorted(kin.parents_of(conn, target_id))
            if p != player_id and contracts._alive(conn, p)
        ]
        t_age = contracts._age(conn, target_id, today_ord)
        is_minor = t_age is not None and t_age < contracts.ACT_AGE
        counterparty = det.get("counterparty") or (
            r_cid if (r_cid and r_cid != player_id)
            else (parents[0] if (is_minor and parents) else target_id)
        )
        c_detail = {**det, "role": role}
        if post is not None:
            # 'Offer a post': the contract carries the post it names; _seal hands it to
            # household_roles.appoint_post (the one dispatcher)
            post_d = dict(post)
            tid = det.get("target_tid") or ""
            if post_d.get("family") == "envoy":
                tids = list(post_d.get("target_tids") or [])
                tid = tid if tid in tids else (tids[0] if tids else "")
                post_d["target_tid"] = tid
            c_detail.update(post=post_d["post_key"], post_detail=post_d, role=role)
            if tid:
                c_detail["target_tid"] = tid

    elif kind == "fostering":
        direction = det.get("direction") or elig_det.get("direction") or "take"
        elig_kids = list(elig_det.get("child_ids") or elig_det.get("eligible_kids") or [])
        if direction == "send":
            child_id = det.get("child_id") or (elig_kids[0] if elig_kids else "")
            if not child_id or (elig_kids and child_id not in elig_kids):
                return {
                    "ok": False,
                    "status": "refused",
                    "kind": kind,
                    "reason": "no eligible child to send as a ward",
                    "lines": [],
                }
            ours = child_id
            theirs = target_id
            counterparty = det.get("counterparty") or target_id
        else:
            child_id = det.get("child_id") or target_id
            ours = player_id
            theirs = child_id
            r_cid = lieges.ruler_of_subject(conn, child_id)
            parents = [
                p for p in sorted(kin.parents_of(conn, child_id))
                if p != player_id and contracts._alive(conn, p)
            ]
            counterparty = det.get("counterparty") or (
                r_cid if (r_cid and r_cid != player_id)
                else (parents[0] if parents else child_id)
            )
        c_detail = {**det, "direction": direction, "child_id": child_id}

    elif kind == "concubine":
        ours = player_id
        theirs = target_id
        guardian = elig_det.get("guardian")
        counterparty = det.get("counterparty") or guardian or target_id
        c_detail = dict(det)

    elif kind == "conversion":
        # CONVERSION V3: a DIRECT two-party ask, asker -> asked (no guardian, no ruler detour: a ruler is
        # asked as himself). The faith asked is the asker's own PUBLIC one, fixed on the contract now.
        from db import conversion
        ours = player_id
        theirs = target_id
        counterparty = target_id
        if not elig_det.get("faith"):
            elig_det = {**conversion.ask_check(conn, player_id, target_id, today_ord)[1]}
        c_detail = {"faith": elig_det.get("faith") or "", "faith_name": elig_det.get("faith_name") or "",
                    "their_faith": elig_det.get("their_faith") or ""}

    elif kind in ("take_vows", "amends"):
        ours, theirs, counterparty = player_id, target_id, target_id
        c_detail = {**elig_det, **det, "via": via}

    else:  # proposal
        ours = det.get("ours") or player_id
        theirs = det.get("theirs") or target_id
        if (ours, theirs) != (player_id, target_id):
            ok_b, why_b, _ = rm.can_betroth(conn, ours, theirs)
            if not ok_b:
                return {
                    "ok": False,
                    "status": "refused",
                    "kind": kind,
                    "reason": why_b or "cannot betroth this pair",
                    "lines": [],
                }
        guardian = elig_det.get("guardian")
        to_ruler = det.get("counterparty") or guardian or (
            target_id if lieges.is_ruler(conn, target_id) else None
        )
        if (
            to_ruler
            and to_ruler != player_id
            and lieges.is_ruler(conn, player_id)
            and lieges.is_ruler(conn, to_ruler)
            and ours in kin.close_kin(conn, player_id)
            and theirs in kin.close_kin(conn, to_ruler)
        ):
            m_via = (
                "present"
                if (
                    via != "letter"
                    and (to_ruler == target_id or contracts._road(conn, player_id, to_ruler) == 0)
                )
                else "letter"
            )
            m_res = matches.offer(
                conn,
                player_id,
                to_ruler,
                {
                    "ours": ours,
                    "theirs": theirs,
                    "matrilineal": bool(det.get("matrilineal")),
                    "alliance": bool(det.get("alliance")),
                },
                today_ord,
                via=m_via,
            )
            if not m_res.get("ok"):
                return {
                    "ok": False,
                    "status": "refused",
                    "kind": kind,
                    "reason": m_res.get("reason") or "proposal refused",
                    "lines": list(m_res.get("lines") or []),
                }
            iid = m_res.get("inst_id") or ""
            c_m_state = m_res.get("contract_state") or ("sealed" if m_res.get("sealed") else "open")
            if iid:
                st_m = dp.load_state(conn)
                inst_m = (st_m.get("instruments") or {}).get(iid)
                if isinstance(inst_m, dict):
                    c_m = contracts.contract_of(inst_m)
                    if isinstance(c_m, dict):
                        c_m["kind"] = "proposal"
                        c_m_state = c_m.get("state") or c_m_state
                    pl_m = inst_m.get("payload")
                    if isinstance(pl_m, dict):
                        pl_m["kind"] = "proposal"
                        pl_m["offer_kind"] = "proposal"
                    dp.save_state(conn, st_m)
                    if c_m_state in ("refused", "void") or inst_m.get("answer") in ("refused", "void"):
                        return {
                            "ok": False,
                            "status": "refused",
                            "accepted": False,
                            "kind": kind,
                            "contract_kind": contract_kind,
                            "contract_id": iid,
                            "inst_id": iid,
                            "contract_state": c_m_state if c_m_state in ("refused", "void") else "refused",
                            "sealed": False,
                            "reason": (c_m.get("end_why") if isinstance(c_m, dict) else None) or "proposal refused",
                            "lines": list(m_res.get("lines") or []),
                        }
            return {
                "ok": True,
                "status": "contract",
                "kind": kind,
                "contract_kind": contract_kind,
                "contract_id": iid,
                "inst_id": iid,
                "contract_state": c_m_state,
                "sealed": bool(m_res.get("sealed") or c_m_state == "sealed"),
                "arrive_day": m_res.get("arrive_day", today_ord),
                "lines": list(m_res.get("lines") or []),
            }
        counterparty = to_ruler or theirs
        c_detail = {
            **det,
            "ours": ours,
            "theirs": theirs,
            "matrilineal": bool(det.get("matrilineal")),
            "alliance": bool(det.get("alliance")),
        }

    p_top, _ = oe._top_title_and_tier(conn, player_id)
    cp_top, _ = oe._top_title_and_tier(conn, counterparty)
    imm = via != "letter" and (
        counterparty == target_id
        or contracts._road(conn, player_id, counterparty) == 0
    )
    eta = 0 if imm else dp.courier_days(
        conn, dp.where_is(conn, player_id), dp.where_is(conn, counterparty)
    )
    c = _call_new_contract(
        conn, player_id, counterparty, ours, theirs, today_ord, eta, contract_kind, c_detail
    )
    body = {
        "ours": ours,
        "theirs": theirs,
        "kind": contract_kind,
        "offer_kind": kind,
        "detail": c_detail,
        "via": via,
        "ask": False,
        "cover": "",
        "contract": c,
    }
    sent = dp.send(
        conn,
        contract_kind,
        player_id,
        counterparty,
        body,
        today_ord,
        from_title=p_top or "",
        to_title=cp_top or "",
        immediate=imm,
    )
    dp.after_commit(conn, sent.get("letters") or [])
    contracts._bump_matters()
    iid = sent["id"]

    st = dp.load_state(conn)
    inst = (st.get("instruments") or {}).get(iid) or {}
    c_now = contracts.contract_of(inst) or c
    c_state = c_now.get("state", "open")
    cp_name = contracts._label(conn, player_id, counterparty) or "them"
    if c_state in ("refused", "void") or inst.get("answer") in ("refused", "void"):
        return {
            "ok": False,
            "status": "refused",
            "accepted": False,
            "kind": kind,
            "contract_kind": contract_kind,
            "contract_id": iid,
            "inst_id": iid,
            "contract_state": c_state if c_state in ("refused", "void") else "refused",
            "sealed": False,
            "reason": c_now.get("end_why") or f"{kind.replace('_', ' ')} refused",
            "lines": [f"The {kind.replace('_', ' ')} offer is refused."],
        }

    if c_state == "sealed":
        line = (f"{cp_name} accepts and becomes your concubine." if kind == "concubine"
                else f"The {kind.replace('_', ' ')} arrangement is sealed.")
    elif imm:
        line = f"Your offer is put to {cp_name} — track it in Before You."
    else:
        days_left = max(1, int(sent.get("arrive_day", today_ord)) - today_ord)
        line = f"Your offer rides by courier to {cp_name} ({days_left} day(s)) — track it in Before You."
    return {
        "ok": True,
        "status": "contract",
        "kind": kind,
        "contract_kind": contract_kind,
        "contract_id": iid,
        "inst_id": iid,
        "contract_state": c_state,
        "sealed": c_state == "sealed",
        "arrive_day": int(sent.get("arrive_day", today_ord)),
        "lines": [line],
    }


def settle_parley_concubine(conn, player_id, target_id, verdict, *, day_ord=None, existing_iid=""):
    """Settle a face-to-face concubine offer in parley: 'accept', 'decline', or 'consider'."""
    from db import contracts, diplomacy as dp, offer_eligibility as oe
    d_ord = int(day_ord if day_ord is not None else contracts._today(conn))
    v = str(verdict or "decline").strip().lower()
    if v not in ("accept", "decline", "consider"):
        v = "decline"
    nm = contracts._label(conn, player_id, target_id) or "She"
    if not existing_iid:
        existing_iid = contracts.open_considering_concubinage(conn, player_id, target_id)[0] or ""

    if v == "decline":
        if existing_iid:
            def _do_decl(st):
                inst = contracts._st_inst(st, existing_iid)
                c = contracts.contract_of(inst)
                if c and c.get("state") == contracts.OPEN:
                    c["considering"] = False
                    contracts._close(c, "refused", d_ord, "declined in parley")
                    inst.update(state="answered", answer="refused", answered_day=d_ord)
            dp.edit(conn, _do_decl)
            contracts._bump_matters()
        return {"ok": True, "verdict": "decline", "sealed": False, "iid": existing_iid,
                "narration": f"*{nm} declines your offer of concubinage.*"}

    if v == "accept":
        ok_s, why_s = contracts._check_concubinage_seal(conn, player_id, target_id, d_ord)
        if not ok_s:
            return {"ok": False, "verdict": "decline", "sealed": False, "reason": why_s,
                    "narration": f"*The concubinage cannot stand ({why_s}).*"}
        res_box = {"sealed": False, "iid": existing_iid}
        def _do_acc(st):
            inst = contracts._st_inst(st, existing_iid) if existing_iid else None
            c = contracts.contract_of(inst) if inst else None
            if inst is None or c is None:
                c = contracts.new_contract(conn, player_id, target_id, player_id, target_id,
                                           d_ord, eta=0, kind="concubinage", detail={})
                iid = dp._new_id(st, "concubinage", player_id, target_id, d_ord)
                inst = {"id": iid, "kind": "concubinage", "from_cid": player_id, "from_title": "",
                        "to_cid": target_id, "to_title": "", "in_person": True, "safe_conduct": True,
                        "sent_day": d_ord, "arrive_day": d_ord, "arrived_day": d_ord,
                        "state": "answered", "answer": "accepted", "answered_day": d_ord, "letter_id": "",
                        "payload": {"ours": player_id, "theirs": target_id, "kind": "concubinage",
                                    "offer_kind": "concubine", "via": "present", "contract": c}}
                st["instruments"][iid] = inst
                res_box["iid"] = iid
            c["considering"] = False
            cp = contracts.party(c, target_id)
            if cp is not None:
                cp.update(knows=True, channel="talk", told_day=d_ord, considering=False,
                          answered=True, answer="yes", reply_day=d_ord, reached=True)
            inst.update(state="answered", answer="accepted", answered_day=d_ord)
            res_box["sealed"] = bool(contracts._seal(conn, inst, c, d_ord, st))
        dp.edit(conn, _do_acc)
        contracts._bump_matters()
        if not res_box["sealed"]:
            return {"ok": False, "verdict": "decline", "sealed": False, "reason": "could not seal concubinage",
                    "narration": "*The concubinage could not be sealed.*"}
        return {"ok": True, "verdict": "accept", "sealed": True, "iid": res_box["iid"],
                "narration": f"*{nm} accepts and becomes your concubine.*"}

    # v == "consider": open (or keep) a considering concubinage contract due in 1-3 days.
    if existing_iid:
        st_e = dp.load_state(conn)
        c_e = contracts.contract_of(contracts._st_inst(st_e, existing_iid)) or {}
        return {"ok": True, "verdict": "consider", "sealed": False, "iid": existing_iid,
                "due_day": int(c_e.get("consider_due_day") or d_ord + 2),
                "narration": f"*{nm} asks for time to think over your offer — track it in Before You.*"}
    ok_s, why_s = contracts._check_concubinage_seal(conn, player_id, target_id, d_ord)
    if not ok_s:
        return {"ok": False, "verdict": "decline", "sealed": False, "reason": why_s,
                "narration": f"*The offer cannot stand ({why_s}).*"}
    p_top, _ = oe._top_title_and_tier(conn, player_id)
    box = {"iid": "", "due_day": d_ord + 2}
    def _do_cons(st):
        c = contracts.new_contract(conn, player_id, target_id, player_id, target_id,
                                   d_ord, eta=0, kind="concubinage", detail={})
        iid = dp._new_id(st, "concubinage", player_id, target_id, d_ord)
        delay = 1 + int(contracts._h01(f"consider|{iid}") * 3)  # 1..3 game days
        due = d_ord + delay
        c["considering"] = True
        c["consider_due_day"] = due
        c["face_day"] = d_ord
        cp = contracts.party(c, target_id)
        if cp is not None:
            cp.update(knows=True, channel="talk", told_day=d_ord, considering=True,
                      answered=False, answer="")
        inst = {"id": iid, "kind": "concubinage", "from_cid": player_id, "from_title": p_top or "",
                "to_cid": target_id, "to_title": "", "in_person": True, "safe_conduct": True,
                "sent_day": d_ord, "arrive_day": d_ord, "arrived_day": d_ord,
                "state": "arrived", "answer": None, "reply_of": None, "letter_id": "",
                "payload": {"ours": player_id, "theirs": target_id, "kind": "concubinage",
                            "offer_kind": "concubine", "via": "present", "contract": c}}
        st["instruments"][iid] = inst
        box.update(iid=iid, due_day=due)
    dp.edit(conn, _do_cons)
    contracts._bump_matters()
    return {"ok": True, "verdict": "consider", "sealed": False, "iid": box["iid"],
            "due_day": box["due_day"],
            "narration": f"*{nm} asks for time to think over your offer — track it in Before You.*"}


def _dispatch_statecraft(conn, player_id, target_id, kind, elig_det, detail, channel, today_date, today_ord):
    det = dict(detail or {})
    if kind == "peace_terms" and not det.get("war_id") and elig_det.get("war_id"):
        det["war_id"] = elig_det["war_id"]
    if kind == "ransom":
        if not det.get("prisoner_id") and not det.get("cid") and elig_det.get("prisoner_ids"):
            det["prisoner_id"] = (elig_det["prisoner_ids"] or [""])[0]
        if elig_det.get("prisoner_ids"):
            det.setdefault("prisoner_ids", list(elig_det["prisoner_ids"]))
    try:
        from db import offers_statecraft
        res = offers_statecraft.make(
            conn, player_id, target_id, kind, det, channel, today_ord
        )
        if not isinstance(res, dict):
            res = {"ok": bool(res)}
        if not res.get("ok"):
            res.setdefault("status", "refused")
        else:
            res.setdefault("status", "sent" if channel == "letter" else "done")
        res.setdefault("kind", kind)
        res.setdefault("lines", [])
        return res
    except ImportError:
        pass

    # Fallback when offers_statecraft.py (P5c) is not yet written on disk:
    from db import diplomacy as dp
    p_top, _ = oe._top_title_and_tier(conn, player_id)
    t_top, _ = oe._top_title_and_tier(conn, target_id)
    imm = channel != "letter"
    payload = {
        "kind": kind,
        "offer_kind": kind,
        "target_id": target_id,
        **det,
    }
    if kind == "peace_terms" and elig_det.get("war_id"):
        payload.setdefault("war_id", elig_det["war_id"])
    if kind == "ransom" and elig_det.get("prisoner_ids"):
        payload.setdefault("prisoner_id", (elig_det["prisoner_ids"] or [""])[0])
    inst_kind = {
        "fealty": "fealty_demand",
        "peace_terms": "peace_offer",
        "ransom": "ransom_demand",
        "faith_petition": "faith_petition",
    }.get(kind, kind)
    sent = dp.send(
        conn,
        inst_kind,
        player_id,
        target_id,
        payload,
        today_ord,
        from_title=p_top or "",
        to_title=t_top or "",
        immediate=imm,
    )
    dp.after_commit(conn, sent.get("letters") or [])
    return {
        "ok": True,
        "status": "sent" if channel == "letter" else "done",
        "kind": kind,
        "inst_id": sent["id"],
        "arrive_day": int(sent.get("arrive_day", today_ord)),
        "lines": [],
    }


def make(conn, player_id, target_id, kind, detail=None, channel="parley", day=None):
    """Unified offer entry point (P5a).
    Returns `{ok, status: 'sent'|'done'|'refused'|'scheduled'|'contract', ...}`."""
    k = oe.canonical_kind(kind)
    ch = _norm_channel(channel)
    if ch not in VALID_CHANNELS:
        return {
            "ok": False,
            "status": "refused",
            "kind": k,
            "reason": f"unknown offer channel: {channel}",
            "lines": [],
        }

    if k == "knighting" and ch == "letter":
        return {
            "ok": False,
            "status": "refused",
            "kind": "knighting",
            "reason": "a knighting cannot be offered by letter; the candidate must stand before you",
            "lines": [],
        }

    if k in ("take_vows", "amends"):
        from db import religious_vows as rv
        elig = rv.offer_check(conn, player_id, target_id, k, detail)
    else:
        elig = oe.one(conn, player_id, target_id, k, today=day, detail=detail)
    if not elig.get("ok"):
        return {
            "ok": False,
            "status": "refused",
            "kind": k,
            "reason": elig.get("reason") or "not eligible",
            "detail": elig.get("detail") or {},
            "lines": [],
        }

    today_date, today_ord = oe._norm_today(conn, day)
    elig_det = elig.get("detail") or {}

    if k == "knighting":
        return _dispatch_knighting(
            conn, player_id, target_id, elig_det, detail, today_date, today_ord
        )

    if k in OFFER_TO_CONTRACT_KIND:
        return _dispatch_contract(
            conn, player_id, target_id, k, elig_det, detail, ch, today_date, today_ord
        )

    if k in STATECRAFT_KINDS:
        return _dispatch_statecraft(
            conn, player_id, target_id, k, elig_det, detail, ch, today_date, today_ord
        )

    return {
        "ok": False,
        "status": "refused",
        "kind": k,
        "reason": "unknown offer kind",
        "lines": [],
    }


# ---------------------------------------------------------------------------
# NPC parity: a house with coin and an empty court post hires talent (C6b Part 7)
# ---------------------------------------------------------------------------
NPC_POST_RESERVE = 1000      # chest a house keeps before it hires (pence)
NPC_POST_ODDS = 25           # percent of qualifying houses that make an offer in a month
NPC_POST_KEYS = ("physician", "tutor")


def npc_offer_posts_step(conn, day_ord):
    """Monthly (the tick calls it): an NPC ruler whose chest clears the reserve and whose court lacks a
    physician or tutor offers the post to the ablest unseated adult of his court, through the SAME
    door the player's offer takes (_dispatch_contract -> contract -> _seal -> appoint_post): the asked
    soul answers by the mind lane / the formula. One offer a house a month, keyed odds. -> offers made."""
    import datetime
    import zlib
    from db import household_roles as hr, lieges, officer_missions as om, skills
    from db.household_generator import role_key_of
    day = int(day_ord)
    today = datetime.date.fromordinal(day)
    made = 0
    pid = lieges.player_id(conn)
    g = om._graph(conn)
    try:
        import tick_engine
        import world_manager
    except Exception:
        tick_engine = world_manager = None
    for lord in sorted({h for h in g["holder"].values() if h and h != pid}):
        # A day-pass step boundary per house (bugs-1121b A2, reviews N4 + C5): this step ran 7-12 s
        # on Day 1 under the guard, stalling a second "Sit here" (bug 20261120-220803). A no-op
        # outside a pass. Nothing is half-written across it (the month cursor is stamped before
        # the loop; `g` is a read snapshot, each offer goes through the contract door's own checks);
        # a save may reopen the database here, so the live handle is re-read. Outside the try:
        # a closing realm's stop must not be swallowed as one house's error.
        if tick_engine is not None:
            tick_engine._dp_step("npc offers")
            conn = world_manager.live_conn(conn)
        try:
            top = om._top_title_of(g, lord)
            if not top or int(g["gold"].get(top, 0)) < NPC_POST_RESERVE:
                continue
            if zlib.crc32(f"npcpost|{lord}|{day // 30}".encode()) % 100 >= NPC_POST_ODDS:
                continue
            fort = hr.fort_of(conn, lord)
            if not fort:
                continue
            pending = hr._open_offer_post_keys(conn, lord)
            vacant = [k for k in NPC_POST_KEYS
                      if f"staff:{k}" not in pending and not hr._staff_holder(conn, fort, k)[0]]
            if not vacant:
                continue
            res = hr._char_map(conn, hr._fort_resident_ids(conn, fort))
            fam = hr._lord_family_ids(conn, lord)
            pool = []
            for cid, ch in sorted(res.items()):
                if ch["dead"] or cid in fam or cid == lord or ch["serves_cid"] or ch["council_of"]:
                    continue
                if "Herald" in ch["roles"] or role_key_of(ch["roles"]) not in (None, "courtier"):
                    continue
                age = hr._age_on(ch["dob"], today)
                if age is None or age < hr.ADULT_POST_AGE:
                    continue
                pool.append(cid)
            for key in vacant:
                best = sorted(pool, key=lambda c: (-skills.skill_of(conn, c, "learning"), c))[:1]
                if not best:
                    continue
                cid = best[0]
                # only the staff family is wanted: the full eligible_posts_for ran the council,
                # herald, castellan and envoy engines per candidate (bug 20261120-220837)
                post = hr.staff_post_for(conn, lord, cid, key, today)
                if post is None:
                    continue
                r = _dispatch_contract(conn, lord, cid, "household_service",
                                       {"roles": [], "posts": [post]}, {"post": post["post_key"]},
                                       "parley", today, day)
                if r.get("ok"):
                    made += 1
                break
        except Exception as exc:
            print(f"[offers] npc post offer skipped for {lord}: {exc}")
    return made
