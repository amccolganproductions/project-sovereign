"""C8 client pass: READ-ONLY views of the traitor's letters for the lord's Letters window. Nothing here changes a rule:
the sale and the answer are plot_betray's (attach_player_betray_offer, answer_betray_offer); this module only reads.

  offer_letter_view(conn, letter, pid) - a traitor's offer as the letter card shows it.
  offer_views(conn, pid)               - {letter_id: view} for every READ offer addressed to the lord (the book's cards).
  sell_options(conn, pid, buyer_cid)   - what the lord could sell, by letter, to buyer_cid.

Kept apart from plot_betray.py / post_api.py so the C8 review fixes there merge cleanly."""
from __future__ import annotations

from db import plots
from db import plot_betray as pb
from db import plot_depose as pd

_rows, _one = plots._rows, plots._one
_OPENED = ("read", "replied")      # statecraft_api._HELD minus the unread states


def _purses(conn, pid: str) -> dict:
    """The two purses the lord may pay from (user ruling: he chooses each time): his privy purse and his treasury
    (his top title's chest). -> {"privy": balance, "treasury": balance | None when he holds no title}."""
    tid = ""
    try:
        tid = str(pb._top_tid(conn, pid) or "")
    except Exception:
        tid = ""
    return {"privy": pb._balance(conn, ("char", pid)),
            "treasury": pb._balance(conn, ("title", tid)) if tid else None}


def offer_letter_view(conn, letter: dict, pid: str) -> dict | None:
    """A traitor's offer as the lord's letter card shows it: the price, whose secrets (as he names them), and whether
    it still stands to be answered. An unpaid preview hides the proof (secret_deed_ids, intel_snap) exactly as
    post_api.read_letter does. None for any other letter or reader.
    status: open | paying | paid | spurned | exposed | over | packet (the paid-for proof itself, nothing to answer).
    purses: {privy: {can, why}, treasury: {can, why}} - Pay is offered from each purse that holds the price."""
    bo = (letter or {}).get("betray_offer")
    if not isinstance(bo, dict) or (letter or {}).get("recipient_cid") != pid:
        return None
    view = {k: v for k, v in bo.items() if not (bo.get("preview_only") and k in ("intel_snap", "secret_deed_ids"))}
    price = int(bo.get("price_d") or 0)
    seller = str(bo.get("seller_cid") or "")
    seller_gone = bool(seller) and not pd._alive(conn, seller)
    plot = pb._plot_of(conn, bo)
    d = pb._detail(plot) if plot else {}
    if price <= 0:
        status = "packet"
    elif not plot:
        status = "open"
    elif d.get("paid"):
        status = "paid"
    elif d.get("pay_letter_id"):
        status = "paying"
    elif d.get("outcome") == "spurned":
        status = "spurned"
    elif plot["state"] == "exposed":
        status = "exposed"
    elif plot["state"] in pb.LIVE:
        status = "open"
    else:
        status = "over"
    if seller_gone and status == "open":
        status = "over"     # C8 r3: a dead seller's offer is over - never an open card with chips that fail
    bal = _purses(conn, pid)
    purses = {}
    for key in ("privy", "treasury"):
        b = bal.get(key)
        if seller_gone:
            purses[key] = {"can": False, "why": "There is no one left to pay."}
        elif b is None:
            purses[key] = {"can": False, "why": "You hold no treasury of your own."}
        elif b < price:
            purses[key] = {"can": False, "why": "It does not hold so much."}
        else:
            purses[key] = {"can": status == "open", "why": ""}
    view.update({"status": status, "seller_gone": seller_gone, "purses": purses,
                 "can_pay": any(p["can"] for p in purses.values()),
                 "why_cannot_pay": "" if any(p["can"] for p in purses.values())
                 else ("There is no one left to pay." if seller_gone else "Neither purse holds so much."),
                 "target_known": False, "target_name": ""})
    try:
        from db import name_knowledge
        tgt = str(bo.get("target_cid") or "")
        if tgt and name_knowledge.knows_name(conn, pid, tgt):
            view.update({"target_known": True, "target_name": pb._name(conn, tgt)})
    except Exception:
        pass
    return view


def offer_views(conn, pid: str) -> dict:
    """{letter_id: offer_letter_view} for every offer letter addressed to the lord that he has opened (a sealed one
    carries nothing - the seal is unbroken)."""
    out = {}
    try:
        from db import post_engine
        for lt in post_engine.all_letters(conn):
            if lt.get("recipient_cid") != pid or not isinstance(lt.get("betray_offer"), dict):
                continue
            if lt.get("state") not in _OPENED:
                continue
            v = offer_letter_view(conn, lt, pid)
            if v:
                out[str(lt["id"])] = v
    except Exception as exc:
        print(f"[betray_views] offer views skipped: {exc}")
    return out


def sell_options(conn, pid: str, buyer_cid: str) -> list[dict]:
    """What the lord could sell, by letter, to `buyer_cid` - one row per soul he holds secrets on or sits where their
    figures are seen, among the buyer's rivals and the lord's own liege, when the buyer is a living landed ruler and
    the lord knows the soul's name. -> [{target_cid, target_name, secrets (count), intel (bool), price_d (formula)}].
    The sale itself is plot_betray.attach_player_betray_offer's (what it checks is the law)."""
    if not pid or not buyer_cid or buyer_cid == pid or not pd._alive(conn, buyer_cid):
        return []
    if not _one(conn, "MATCH (c:Character {id: $c})-[:HOLDS_TITLE]->(t:TitleNode) RETURN t.id ORDER BY t.id LIMIT 1",
                {"c": buyer_cid}):
        return []
    cands: list[str] = []
    for q in ("MATCH (b:Character {id: $b})-[:IS_RIVAL]->(t:Character) WHERE coalesce(t.is_dead, false) = false "
              "RETURN DISTINCT t.id ORDER BY t.id LIMIT 12",
              "MATCH (t:Character)-[:IS_RIVAL]->(b:Character {id: $b}) WHERE coalesce(t.is_dead, false) = false "
              "RETURN DISTINCT t.id ORDER BY t.id LIMIT 12"):
        for (t,) in _rows(conn, q, {"b": buyer_cid}):
            if str(t) not in cands:
                cands.append(str(t))
    try:
        from db import lieges
        lg = str(lieges.liege_of(conn, pid) or "")
        if lg and lg not in cands:
            cands.append(lg)
    except Exception as exc:
        print(f"[betray_views] sell options: liege skipped: {exc}")
    try:
        from db import name_knowledge
        knows = lambda c: name_knowledge.knows_name(conn, pid, c)    # noqa: E731
    except Exception:
        knows = lambda c: True                                       # noqa: E731
    out = []
    for t in cands:
        if t in (pid, buyer_cid) or not knows(t):
            continue
        n = len(pb.sellable_secrets(conn, pid, t))
        intel = pb.has_intel_access(conn, pid, t)
        if not n and not intel:
            continue
        out.append({"target_cid": t, "target_name": pb._name(conn, t), "secrets": n, "intel": intel,
                    "price_d": pb.price_for(n, intel)})
    return out
