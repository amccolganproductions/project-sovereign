"""scene_consent - the end-of-scene intimacy decision is the SOULS' OWN (bf1107b P3).

User 11-07: "End of scene, I don't think it should be server, that should be the fall back, it
should be a model decision."  npc_scene._budget_consent used to decide mechanically (attraction
above zero both ways + contact_engine.consent_mechanical).  Now each of the two souls is asked
under SCENE_CONSENT_SYS, the man also choosing finish or withdraw; the mechanical decision stays
as the FALLBACK (no model, the call failed, the answer illegal).

WHERE IT RUNS.  The two model calls ride the scene's own SceneJob (npc_scene._advance_gen yields a
ConsentRequest where it would yield the dialogue request): build() is the DATABASE half on the
request thread, call() the model half on the background slot (conn-free, never touching _scene or
_held_poses), and the settle + close happen in the commit half on the request thread.  This module
holds the prompt, the payload and the model calls; the settle itself stays in npc_scene.

USER 11-08: this module is NO LONGER CALLED ON THE MODEL PATH. Consent is the soul's own answer to an
offer in the talk (npc_scene._moment_step: the seeker's last line, the other's answer, through the parley
prompt). Only the mechanical fallback (no model) still runs, from npc_scene._budget_consent.

The hard server gates (minor fence, orientation, Chaste unless bound) are NOT here: a pair that
fails them is never asked (npc_scene._consent_ctx).
"""
import json

# PROMPT (Opus, bf1107 r2, user 11-07: "it should be a model decision"). No example lines (law).
SCENE_CONSENT_SYS = (
    "You are one person in a medieval household in the year 1066. You and another have spent "
    "an hour in each other's company and are now close and intimate, and the moment has come "
    "to decide whether to go further: to have intercourse, here and now, as you are. The user "
    "message is JSON: who you are (name, sex, age, station, faith and how strictly you hold "
    "it, your traits and hidden traits, your sexual orientation, whether you are married and "
    "to whom), who they are (the same), how you regard them (opinion, trust, attraction), "
    "what passed between you in this scene, the room and who else is near, and whether a child "
    "could come of it.\n"
    "Decide as THIS person would, by your own nature, faith, wants and fears and your feeling "
    "for the other: desire, love, loneliness, ambition or need may draw you on; fear of "
    "discovery, of a child, of sin, of your spouse, or simple unwillingness may hold you back. "
    "A refusal is as true an answer as consent.\n"
    "If you are a man and you consent, say also whether you would finish within her "
    "('finish') or draw back before the end ('withdraw'), by your nature, what she is to you, "
    "and whether a child of hers would be welcome or ruin. Otherwise leave it null.\n"
    "Reply STRICT JSON: {\"choice\": \"yes\" | \"no\", \"finish\": \"finish\" | \"withdraw\" | "
    "null, \"reason\": \"<one sentence in your own first person: why, as you would put it to "
    "yourself>\"}."
)

CALL_TIMEOUT_S = 25.0
MAX_SCENE_LINES = 14
FINISHES = ("finish", "withdraw")


def model_available(client):
    """Is there a model to ask?  (The probe replaces this.)"""
    try:
        import os
        if os.environ.get("SOVEREIGN_NO_LLM") == "1":
            return False
    except Exception:
        pass
    return client is not None


def _call_model(client, system, payload):
    """One short JSON decision: the parsed dict, or None.  The probe replaces this function;
    never a live model in a probe.  Conn-free: it runs on the background slot."""
    try:
        from llm_util import chat_json
        return chat_json(client, system, json.dumps(payload, ensure_ascii=False),
                         temperature=0.6, max_tokens=200, timeout=CALL_TIMEOUT_S)
    except Exception as exc:
        print(f"[scene-consent] model call failed: {exc}")
        return None


def interpret(reply, is_man):
    """A model reply -> {"choice", "finish", "reason"} or None when it names no legal choice."""
    if not isinstance(reply, dict):
        return None
    choice = str(reply.get("choice") or "").strip().lower()
    if choice not in ("yes", "no"):
        return None
    finish = str(reply.get("finish") or "").strip().lower()
    if not (is_man and choice == "yes" and finish in FINISHES):
        finish = None
    reason = " ".join(str(reply.get("reason") or "").split())[:220]
    return {"choice": choice, "finish": finish, "reason": reason}


# --------------------------------------------------------------------------- payload (DB reads)

def _band(score):
    """A feeling in words, never a number."""
    s = int(score or 0)
    if s >= 60:
        return "deep"
    if s >= 25:
        return "warm"
    if s > 0:
        return "mild"
    if s == 0:
        return "none"
    if s > -25:
        return "cool"
    return "hostile"


def _piety_word(p):
    p = int(p or 0)
    if p >= 70:
        return "devout, holds it strictly"
    if p >= 35:
        return "observant"
    return "lax about it"


def _name(conn, cid):
    try:
        r = conn.execute("MATCH (c:Character {id: $id}) RETURN c.name", {"id": cid})
        if r.has_next():
            return r.get_next()[0] or ""
    except Exception:
        pass
    return ""


def _soul(conn, cid, hidden):
    """What one person's page reads: name, sex, age, station, faith, traits, orientation,
    spouses.  `hidden` False for the OTHER party: no one reads another's hidden traits."""
    out = {}
    try:
        res = conn.execute(
            "MATCH (c:Character {id: $id}) RETURN c.name, c.gender, c.sexuality, "
            "c.visible_traits, c.hidden_traits, c.values, c.piety", {"id": cid})
        if res.has_next():
            r = res.get_next()
            out["name"] = r[0] or ""
            out["sex"] = r[1] or ""
            out["traits"] = list(r[3] or []) + list(r[5] or [])
            if hidden:
                out["hidden_traits"] = list(r[4] or [])
                out["orientation"] = r[2] or ""
                out["faith_strictness"] = _piety_word(r[6])
    except Exception:
        pass
    try:
        from db import contact_engine as ce
        out["age"] = ce.ages_of(conn, (cid,)).get(cid)
    except Exception:
        pass
    try:
        from db import annals
        out["station"] = annals.station_band(conn, cid)
    except Exception:
        pass
    try:
        from db import religion
        out["faith"] = religion.religion_of(conn, cid)[1] or ""
    except Exception:
        pass
    try:
        from db import deed_witness
        sp = [_name(conn, s) for s in deed_witness.spouses_of(conn, cid)]
        out["married_to"] = [x for x in sp if x] or "no one"
    except Exception:
        pass
    return out


def _child_possible(conn, a, b):
    try:
        from db import bind_gate, lifecycle_engine as le, contact_engine as ce
        man = bind_gate.coupling_man(conn, [a, b])
        if man is None:
            return False
        woman = b if man == a else a
        age = ce.ages_of(conn, (woman,)).get(woman)
        if age is not None and age > 46:
            return False
        return le.pregnancy_of(conn, woman) is None
    except Exception:
        return False


def build_payloads(conn, sc, ac, bc, locations):
    """{cid: payload} for both souls, with every database read done (request thread).
    -> (payloads, man_cid_or_None)."""
    from db import lovers
    lines = [str(x) for x in (sc.get("lines") or []) if str(x).strip()][-MAX_SCENE_LINES:]
    place, near = "", []
    try:
        room = (locations or {}).get(ac) or sc.get("room")
        if room:
            r = conn.execute("MATCH (l:LocationNode {id: $id}) RETURN l.name", {"id": room})
            if r.has_next():
                place = r.get_next()[0] or ""
            ids = [c for c, loc in (locations or {}).items()
                   if loc == room and c not in (ac, bc)][:6]
            near = [_name(conn, c) or "someone" for c in ids]
    except Exception:
        pass
    child = _child_possible(conn, ac, bc)
    man = None
    try:
        from db import bind_gate
        man = bind_gate.coupling_man(conn, [ac, bc])
    except Exception:
        pass
    out = {}
    for me, other in ((ac, bc), (bc, ac)):
        out[me] = {
            "you": _soul(conn, me, True),
            "they": _soul(conn, other, False),
            "how_you_regard_them": {
                "opinion": _band(lovers._edge_score(conn, "OPINION_OF", me, other)),
                "trust": _band(lovers._edge_score(conn, "TRUST_OF", me, other)),
                "attraction": _band(lovers._edge_score(conn, "ATTRACTION_TO", me, other)),
            },
            "what_passed_between_you": lines,
            "the_room": place or "a room of the keep",
            "others_near": near or "no one",
            "a_child_could_come_of_it": child,
        }
    return out, man


class ConsentRequest:
    """The scene job's request for the two decisions: the same three verbs as
    parley_turn.GenRequest, so SceneJob runs it unchanged.  `consent` marks the job."""
    consent = True

    def __init__(self, client, payloads, man, ac, bc):
        self.client = client
        self.payloads = payloads
        self.man = man
        self.args = (None, {"id": ac})       # SceneJob.speaker_cid reads args[1]["id"]
        self.cids = (ac, bc)

    def build(self):
        return self.payloads                 # the database reads were done in the prepare

    def call(self, plan):
        out = {}
        for cid in self.cids:
            out[cid] = interpret(_call_model(self.client, SCENE_CONSENT_SYS, plan[cid]),
                                 cid == self.man)
        return out

    def run(self):
        return self.call(self.build())
