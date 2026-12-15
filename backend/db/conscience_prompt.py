"""conscience_prompt.py — compact pre-decision conscience & legal-stakes tail reminder.
Pure-data (`ConscienceFacts`, `render_warning`) + fail-soft DB layer (`evaluate_action`, `warning_for_action`, `dialogue_tail_warning`)."""
from __future__ import annotations
from dataclasses import dataclass
import json, re
from db import justice_model as _jm

FEAR_NOTABLE = 20  # feel_words.approx_fear boundary ('intimidated' / 'terrified')
FORMAL_CRIMES: frozenset[str] = frozenset(_jm.CRIMES.keys())
_ALIASES = {a: k for k, s in (
    ("theft", "steal pickpocket cheating"), ("housebreaking", "burglary housebreak pick_lock"), ("embezzlement", "skim embezzle graft"),
    ("perjury", "false_witness suborned"), ("extortion", "extorted blackmail extort"), ("treason", "plot plot_begun conspired pledged sold_secret opened_gate"),
    ("intimacy", "be_intimate lie_together lie_with intercourse"), ("oath_breaking", "refused_fealty betrothal_broken alliance_broken repudiation concubine_put_aside"),
    ("torture", "cruelty prisoner_tortured prisoner_executed"), ("espionage", "spy inform informer informer_service spy_defected kin_informant envoy_defected"),
    ("willing_bite_exposure", "ask_drink offer_neck"), ("tenderness", "kiss"), ("public_nudity", "undress"), ("slight", "slap"), ("assault", "strike"),
    ("murder", "kill"), ("bribery", "bribe"), ("prisoner_sacrificed", "sacrifice"), ("unjust_arrest", "arrest_unjust"), ("unlawful_search", "search_unlawful"),
    ("church_seized", "seize_church"), ("heresy", "secret_faith_exposure"),
) for a in s.split()}
_HARMLESS = frozenset("shove push push_away hug dance arm hold_hands walk ask_way".split())
_INTIMATE = frozenset("intimacy tenderness lie_beside adultery fornication against_nature incest child_wrong bastardy_finish".split())
_HOSTILE = frozenset("assault poison murder bite child_wrong treason theft embezzlement housebreaking extortion slander perjury slight struck_yielding torture prisoner_sacrificed unjust_arrest unlawful_search hospitality_breach espionage oath_breaking".split())
_DANGEROUS = frozenset("assault poison murder bite treason housebreaking smuggling extortion heresy apostasy espionage struck_yielding".split())
_DEED_MAP = {"housebreaking": "housebreak", "extortion": "extorted", "treason": "conspired", "heresy": "concealment", "apostasy": "converted",
             "lie_beside": "tenderness", "public_pda": "tenderness", "alcohol": "", "oath_breaking": "refused_fealty", "hospitality_breach": "assault",
             "torture": "prisoner_tortured", "espionage": "informer_service", "willing_bite_exposure": "bite", "blackmail_comply": "complicity",
             "private_falsehood": "false_witness", "false_denial": "false_witness", **{k: "intimacy" for k in "child_wrong incest adultery fornication against_nature public_nudity clerical_vow_breach bastardy_finish".split()}}
_EXTRA_TRAITS = {k: tuple(v.split()) for ks, v in (
    ("theft housebreaking smuggling", "Just"), ("trespass oath_breaking", "Honest Just"), ("perjury private_falsehood false_denial", "Loyal"),
    ("slander", "Just Compassionate"), ("assault", "Compassionate Forgiving Just"), ("poison", "Honest"), ("murder", "Forgiving"),
    ("child_wrong", "Compassionate Just Zealous"), ("incest", "Zealous Just"), ("adultery clerical_vow_breach", "Loyal Honest Zealous"),
    ("fornication against_nature", "Zealous"), ("apostasy", "Zealous Loyal"), ("self_pleasure alcohol", "Temperate"), ("public_nudity public_pda", "Shy Humble"),
    ("hospitality_breach", "Loyal Generous Honest"), ("torture prisoner_sacrificed", "Just Forgiving"), ("willing_bite_exposure", "Chaste Craven"),
    ("blackmail_comply", "Stubborn Brave"), ("slight", "Calm Compassionate Forgiving Craven"),
) for k in ks.split()}
_NW_RULES = tuple((frozenset(ks.split()), tuple(ws.split())) for ks, ws in (
    ("theft embezzlement housebreaking false_measure", "steal thief rob cheat skim lock"), ("perjury private_falsehood false_denial slander bribery", "lie false oath swear perjur slander deceiv bribe"),
    ("assault poison murder bite torture struck_yielding", "strike hit beat harm kill murder poison slay blood torture cruel bite yield"),
    ("treason oath_breaking espionage extortion blackmail_comply hospitality_breach unjust_arrest", "betray treason plot oath liege lord fealty spy blackmail extort guest"),
    ("intimacy tenderness lie_beside adultery fornication against_nature bastardy_finish clerical_vow_breach", "adulter unfaithful betray spouse wife husband vow chast unwed bastard celib"),
    ("incest", "kin blood family incest"), ("child_wrong", "child innocent harm"), ("heresy apostasy church_seized usury alcohol", "faith church heresy forsake sacrilege usury wine drink alcohol"),
))
_ALCOHOL_RE = re.compile(r"\b(wine|ale|beer|mead|cider|claret|hippocras|sack|brandy|spirits|liquor)\b", re.I)
_TABOO_NOTES = {
    "usury": "lending at interest marks you a usurer", "church_seized": "seizing church lands stirs unrest and angers faithful neighbours",
    "oath_breaking": "breaking sworn faith turns allies into rivals and risks your lands", "hospitality_breach": "harming a guest under your roof blackens your name",
    "unjust_arrest": "seizing without lawful cause reads as tyranny", "unlawful_search": "searching a private chamber without cause angers the household",
    "torture": "putting a prisoner to pain stains your name for cruelty", "struck_yielding": "striking a yielded foe strips away any duel's protection",
    "espionage": "if caught spying, a lord may gaol or execute you",
    "private_falsehood": "lying to an inquiry is not court perjury, yet being caught ruins trust and draws suspicion",
    "false_denial": "denying what you did is not perjury, yet proof shatters whatever trust remains",
}
_BM_NOTES = {"silence": "swearing silence makes you complicit without erasing their hold", "vote": "selling your council vote corrupts your office without erasing their hold",
             "tell": "betraying another's secret breaks faith without freeing you from their hold", "favour": "granting this favour draws you deeper in without erasing their hold",
             "plot_join": "granting this favour draws you deeper in without erasing their hold"}
_ABRAHAMIC = frozenset("rel_catholic rel_orthodox rel_sunni rel_jewish".split())
_STRICT_MORAL, _NON_STRICT_FAITHS = _ABRAHAMIC | {"rel_cathar"}, frozenset("rel_norse rel_tengri rel_slavic rel_matriarchal rel_atheism".split())
_VERB_LABELS = {"intimacy": "being intimate with", "tenderness": "kissing", "lie_beside": "lying beside", "assault": "striking", "murder": "killing", "poison": "poisoning", "slight": "slapping", "struck_yielding": "striking"}

@dataclass
class ConscienceFacts:
    action_kind: str = ""; action_label: str = ""; target_name: str = ""; county_faith_id: str = ""; church_court_active: bool = False
    crime_key: str = ""; crime_word: str = ""; secondary_crime_word: str = ""; forum: str = ""; court_name: str = ""
    legal_consequences: tuple[str, ...] = (); local_exempt_wrong: str = ""; lawful_exemption: bool = False
    own_faith_id: str = ""; own_faith_name: str = ""; secret_faith_id: str = ""; secret_faith_name: str = ""
    faith_sins: tuple[str, ...] = (); faith_exempt_note: str = ""; clerical_vow_breach: bool = False; secret_faith_exposure: bool = False
    orientation_conflict: str = ""; spouse_bonds: tuple[tuple[str, str, str], ...] = (); lover_bonds: tuple[tuple[str, str], ...] = ()
    betrothed_bonds: tuple[tuple[str, str], ...] = (); target_relation: str = ""; target_feel: str = ""; requester_name: str = ""; requester_fear: str = ""
    conflicting_traits: tuple[str, ...] = (); conflicting_values: tuple[str, ...] = (); never_would_match: str = ""
    non_crime_notes: tuple[str, ...] = (); witness_names: tuple[str, ...] = (); room_is_public: bool = False; is_noble: bool = False; oft_guilty: int = 0

    def has_stakes(self) -> bool:
        pers = bool(self.faith_sins or self.clerical_vow_breach or self.orientation_conflict or self.spouse_bonds or self.lover_bonds or self.betrothed_bonds or self.conflicting_traits or self.conflicting_values or self.never_would_match or self.non_crime_notes)
        return pers if self.lawful_exemption else (pers or bool(self.crime_key or self.crime_word or self.local_exempt_wrong or self.secret_faith_exposure))

def _safe(fn, default=None):
    try: return fn()
    except Exception: return default
def _join(items) -> str:
    s = [str(x).strip() for x in (items or ()) if str(x or "").strip()]
    return s[0] if len(s) == 1 else (", ".join(s[:-1]) + " and " + s[-1]) if s else ""
def _fear_phrase(word: str, name: str) -> str: return f"you are {word} {'by' if word == 'intimidated' else 'of'} {name}"
def _fmt_wits(names) -> str:
    out = list(dict.fromkeys(str(n).strip() for n in (names or ()) if str(n or "").strip()))
    return _join(out) if len(out) <= 4 else ", ".join(out[:3]) + f", and {len(out) - 3} others"

def render_warning(facts: ConscienceFacts) -> str:
    """Render 1 compact tail block (at most 3 tight sentences, never forbidding)."""
    if not isinstance(facts, ConscienceFacts) or not facts.has_stakes(): return ""
    import dialogue_dynamic_ext as ddx
    cl = ([facts.orientation_conflict.strip().rstrip(".")] if facts.orientation_conflict else []) + [f"you are wed to {sp} ({fl}{f' — {ex}' if ex else ''})" for sp, fl, ex in facts.spouse_bonds[:2]] + [f"your lover {lv} ({fl})" for lv, fl in facts.lover_bonds[:1]] + [f"your betrothed {bt} ({fl})" for bt, fl in facts.betrothed_bonds[:1]]
    if facts.target_name and (facts.target_relation or facts.target_feel):
        rel = f" ({facts.target_relation})" if facts.target_relation else ""
        cl.append(f"toward {facts.target_name}{rel}: {facts.target_feel}" if facts.target_feel else f"{facts.target_name} is {facts.target_relation}")
    if facts.requester_name and facts.requester_fear: cl.append(f"{_fear_phrase(facts.requester_fear, facts.requester_name)}, so refusing carries danger too")
    fn = facts.secret_faith_name or facts.own_faith_name
    if facts.faith_sins and fn:
        sins = [s.strip().rstrip(".") for s in facts.faith_sins if s and s.strip()]
        cl.append(ddx.fill(ddx.DYN_CONSCIENCE_FAITH_SIN, faith=fn, sins=(f"{sins[0]} a sin" if len(sins) == 1 else f"{_join(sins)} grave sins")))
    elif facts.faith_exempt_note and fn: cl.append(ddx.fill(ddx.DYN_CONSCIENCE_FAITH_EXEMPT, faith=fn, what=facts.faith_exempt_note))
    tb = list(facts.conflicting_traits) + (["you hold " + _join(facts.conflicting_values) + " dear"] if facts.conflicting_values else [])
    if tb: cl.append(f"it cuts against who you are ({', '.join(tb)})")
    if facts.never_would_match: cl.append(f"you have held you would never {facts.never_would_match.rstrip('.')}")
    cl.extend(str(note).strip().rstrip(".") for note in facts.non_crime_notes[:2])
    sents = [(lead[0].upper() + lead[1:] + ".") for lead in ("; ".join(cl),) if lead]
    wt = _fmt_wits(facts.witness_names)
    wt_tail = f", with {wt} in earshot" if wt else (", in a public place" if facts.room_is_public else "")
    if facts.crime_word and facts.court_name:
        cr = f"{facts.crime_word} (along with {facts.secondary_crime_word})" if (facts.secondary_crime_word and facts.secondary_crime_word != facts.crime_word) else facts.crime_word
        sents.append(ddx.fill(ddx.DYN_CONSCIENCE_LEGAL_COURT, crime=cr, court=facts.court_name, consequences=(f" ({'; '.join(facts.legal_consequences)})" if facts.legal_consequences else ""), witnesses=wt_tail))
    elif facts.local_exempt_wrong: sents.append(ddx.fill(ddx.DYN_CONSCIENCE_LEGAL_EXEMPT, wrong=facts.local_exempt_wrong, witnesses=wt_tail))
    elif wt: sents.append(ddx.fill(ddx.DYN_CONSCIENCE_WITNESSES, names=wt))
    elif facts.room_is_public: sents.append(ddx.DYN_CONSCIENCE_PUBLIC_ROOM)
    return ddx.fill(ddx.DYN_CONSCIENCE_FRAME, what=(facts.action_label or facts.crime_word or facts.action_kind or "this").strip(), body=" ".join(sents), closing=ddx.DYN_CONSCIENCE_CLOSING) if sents else ""

def _one(conn, q: str, p: dict | None = None): return None if conn is None else _safe(lambda: (lambda r: r.get_next() if r.has_next() else None)(conn.execute(q, p or {})))
def _score(conn, tab: str, a: str, b: str, ex: dict) -> int | None:
    if isinstance(ex.get("scores"), dict) and (tab, a, b) in ex["scores"]: return int(ex["scores"][(tab, a, b)])
    row = _one(conn, f"MATCH (x:Character {{id: $a}})-[r:{tab}]->(y:Character {{id: $b}}) RETURN r.score", {"a": a, "b": b}) if (conn is not None and a and b) else None
    return int(row[0]) if row and row[0] is not None else None

def _char_profile(conn, cid: str, hint: dict | None = None) -> dict:
    p = {"id": cid or "", "name": "", "gender": "", "sexuality": "", "age": None, "is_noble": False, "roles": [], "visible_traits": [], "hidden_traits": [], "values": [], "soul": {}, "oft_guilty": 0, "outlawed": False, "serves_cid": "", "council_of": "", "religion": "", "secret_religion": ""}
    if isinstance(hint, dict):
        for k in p:
            if hint.get(k) is not None: p[k] = list(hint[k]) if isinstance(p[k], list) else (_safe(lambda v=hint[k]: json.loads(v), {}) if k == "soul" and isinstance(hint[k], str) and hint[k].strip() else hint[k])
    if conn is not None and cid:
        # Base schema.py columns only; lazy justice_engine._ALTERS read separately
        row = _one(conn, "MATCH (c:Character {id: $id}) RETURN c.name, c.gender, c.sexuality, coalesce(c.is_noble, false), c.roles, c.visible_traits, c.hidden_traits, c.values, coalesce(c.soul, ''), coalesce(c.serves_cid, ''), coalesce(c.council_of, '')", {"id": cid})
        if row:
            for i, k in ((0, "name"), (1, "gender"), (2, "sexuality"), (9, "serves_cid"), (10, "council_of")): p[k] = p[k] or row[i] or ""
            for i, k in ((4, "roles"), (5, "visible_traits"), (6, "hidden_traits"), (7, "values")): p[k] = p[k] or (list(row[i]) if row[i] else [])
            p["is_noble"] = bool(p["is_noble"] or row[3])
            if not p["soul"] and row[8]: p["soul"] = _safe(lambda: json.loads(row[8]) if isinstance(row[8], str) else dict(row[8]), {})
        jrow = _one(conn, "MATCH (c:Character {id: $id}) RETURN coalesce(c.oft_guilty, 0), coalesce(c.outlawed, false)", {"id": cid})
        if jrow: p["oft_guilty"], p["outlawed"] = (int(jrow[0]) if p["oft_guilty"] == 0 and jrow[0] else p["oft_guilty"]), bool(p["outlawed"] or jrow[1])
        from db import deeds, justice_engine as je
        if not p["is_noble"]: p["is_noble"] = bool(_safe(lambda: je._is_noble(conn, cid), False))
        if p["age"] is None: p["age"] = _safe(lambda: deeds.age_now(conn, cid))
    for k in ("visible_traits", "hidden_traits", "values"): p[k] = [str(x).split("(", 1)[0].strip() for x in p[k] if str(x or "").strip()]
    low = str(p["sexuality"] or "").strip().lower()
    p["sexuality"] = "Asexual" if low.startswith("asexual") else "Heterosexual" if low in ("straight", "heterosexual") else "Homosexual" if low in ("gay", "lesbian", "homosexual") else "Bisexual" if low.startswith("bi") else str(p["sexuality"] or "").strip()
    return p

def _resolve_faith_and_county(conn, cid: str, prof: dict, county_id: str | None, place_id: str | None, ex: dict):
    from db import deeds, faith_policy, religion, religion_catalog as rc
    _r = lambda raw: (rc.resolve_id(str(raw).strip()) if str(raw or "").strip() in rc.CATALOG or str(raw or "").strip() in rc.ALIASES else (rc.id_for_name(str(raw).strip()) if str(raw or "").strip() in rc._NAME_TO_ID else "")) if raw else ""
    op, sec, co, cf = _r(ex.get("own_faith_id") or prof.get("religion")), _r(ex.get("secret_faith_id") or prof.get("secret_religion")), str(county_id or ex.get("county_id") or ""), _r(ex.get("county_faith_id"))
    if conn is not None:
        if cid and not op: op = _r(_safe(lambda: religion.religion_of(conn, cid)[0], ""))
        if cid and not sec: sec = _r(_safe(lambda: religion.secret_religion_of(conn, cid), ""))
        if not co:
            pid = place_id or ((_one(conn, "MATCH (c:Character {id: $id})-[:LOCATED_IN]->(l:LocationNode) RETURN l.id ORDER BY l.id LIMIT 1", {"id": cid}) or [""])[0] if cid else "")
            if pid: co = _safe(lambda: deeds.county_of_place(conn, pid), "") or ""
        if not cf and co: cf = _r(_safe(lambda: deeds.county_law(conn, co)[0], ""))
    active = bool(ex["church_court_active"]) if ex.get("church_court_active") is not None else bool(cf and rc.church_forum(cf))
    if active and ex.get("church_court_active") is None and conn is not None and co: active = bool(_safe(lambda: faith_policy.church_court_sits(conn, co), active))
    return op, (rc.get(op)["name"] if op else ""), sec, (rc.get(sec)["name"] if sec else ""), co, cf, active

def _consequences(conn, cid: str, crime: str, forum: str, *, is_noble: bool, oft: int, cf_id: str, v_noble: bool, v_rank: str):
    from db import church_court as cc, finance_model as fm, justice_engine as je, punishments, religion_catalog as rc
    spec = _jm.spec_or_none(crime)
    if not spec: return "", ()
    sev, cls, bot, wite = int(spec["severity"]), spec["class"], int(spec["bot"]), int(spec["wite"])
    if forum == "church":
        head = rc.church_head_title(cf_id) if cf_id else ""; cname = f"the {head}'s church court" if head else "the church court"
        return (cname, ("recantation, fine, gaol, exile, or " + ("excommunication" if is_noble else "burning at the stake"),)) if crime == "heresy" else (cname, (", ".join([f"{fm.fmt_lsd(cc.penance_fee(sev))} penance", "public shaming"] + (["or excommunication"] if sev >= cc.EXCOMMUNICATE_FROM_SEVERITY else [])),))
    r = _safe(lambda: je.court_for(conn, cid, crime, "", "")) if (conn is not None and cid) else None
    cname = "the shire court" if (r if r in ("shire", "hall") else ("shire" if is_noble else "hall")) == "shire" else "the lord's hall moot"
    bits = ([f"{fm.fmt_lsd(_jm.wergild_of(v_rank, is_noble=v_noble))} wergild and {fm.fmt_lsd(wite)} fine"] if crime == "murder" else ([f"{fm.fmt_lsd(bot + wite)} in fines"] if (bot or wite) else []))
    if not is_noble and cls in _jm.CORPORAL_CLASSES and sev <= _jm.CORPORAL_MAX_SEVERITY:
        _ok = lambda d: conn is None or not cid or not _safe(lambda: punishments.station_refusal(conn, {"accused_id": cid, "crime": crime}, d), False)
        corp = [w for d, lst, w in (("stocks", _jm.STOCKS_CRIMES, "stocks"), ("flog", _jm.FLOG_CRIMES, "flogging")) if crime in lst and _ok(d)] + (["branding"] if crime in _jm.BRAND_CRIMES and oft >= 1 and _ok("brand") else [])
        if corp: bits.append(_join(corp))
    gt = "" if is_noble else " and loss of post and bed"
    tier = f"weeks in gaol{gt}, outlawry (wolf's head), or hanging" if cls == _jm.GRAVE_CLASS else "outlawry (wolf's head) or hanging" if sev >= _jm.CAPITAL_SEVERITY else f"gaol{gt}, banishment, or outlawry (wolf's head)" if sev >= _jm.OUTLAW_SEVERITY else (f"gaol{gt}, or banishment" if gt else "gaol or banishment") if sev >= 4 else "if pressed by the householder" if crime == "trespass" else ""
    if tier: bits.append(tier)
    if oft >= _jm.FELONY_OFT_GUILTY - 1 and sev < _jm.CAPITAL_SEVERITY and crime != "trespass": bits.append("a third felony conviction can bring the rope")
    return cname, tuple(bits)

def _personal_sins(kind: str, crime: str, fid: str, *, same_sex: bool, married_other: bool, unwed: bool, kin: bool, minor: bool, clergy_cel: bool, guest: bool, ss_exempt: bool, cf_id: str, sec_fid: str):
    if not fid: return (), "", False
    from db import religion_catalog as rc
    doc, pt = rc.get(fid).get("doctrine") or {}, rc.get(fid).get("piety_traits") or {}
    special, sin_t = set(doc.get("special") or ()), set(doc.get("sin_templates") or ())
    int_ctx = kind in _INTIMATE or crime in ("adultery", "fornication", "against_nature", "incest", "child_wrong")
    exempt = "love between two of one sex" if (int_ctx and (same_sex or kind == "against_nature") and ss_exempt) else ""
    ss_sin = int_ctx and (same_sex or kind == "against_nature") and not ss_exempt and fid in _ABRAHAMIC
    sins = [lbl for cond, lbl in (
        (clergy_cel and kind in (_INTIMATE | {"clerical_vow_breach"}), "breaking your celibacy vows"), (kind == "alcohol" and "no_alcohol" in special, "drinking wine or strong drink"),
        (kind == "alcohol" and "no_alcohol" not in special and pt.get("Drunkard", 0) <= -10, "drunkenness"), ((kind == "hospitality_breach" or (guest and kind in _HOSTILE)) and "sacred_hospitality" in special, "breaking sacred hospitality"),
        (kind == "prisoner_sacrificed" and not doc.get("human_sacrifice"), "human sacrifice"), (int_ctx and (minor or kind == "child_wrong") and fid != "rel_atheism", "harming a child"),
        (int_ctx and (kin or kind == "incest") and fid != "rel_atheism", "incest"), (int_ctx and (married_other or kind == "adultery") and fid in _STRICT_MORAL, "adultery"), (ss_sin, "same-sex intimacy"),
        (int_ctx and unwed and not married_other and not kin and not minor and not (same_sex and ss_exempt) and not ss_sin and kind in ("intimacy", "fornication", "bastardy_finish") and fid in _STRICT_MORAL, "unwed intimacy"),
        (int_ctx and kind in ("tenderness", "lie_beside") and married_other and "tryst" in sin_t and fid in _STRICT_MORAL, "an unfaithful tryst"),
        (kind == "self_pleasure" and fid in ("rel_catholic", "rel_orthodox", "rel_sunni", "rel_cathar"), "indulging lust"), (kind in ("murder", "poison") and kin and fid != "rel_atheism", "kinslaying"),
        (kind in ("murder", "poison") and not kin and fid == "rel_cathar", "shedding blood"), (kind in ("murder", "poison") and not kin and fid in _ABRAHAMIC, "unlawful killing"),
        (kind in ("assault", "torture", "struck_yielding") and fid == "rel_cathar", "bloodshed"), (kind in ("torture", "struck_yielding") and fid == "rel_matriarchal", "cruelty"),
        (kind in ("treason", "oath_breaking", "espionage") and fid in ("rel_norse", "rel_tengri", "rel_slavic"), "oath-breaking"),
        (kind in ("perjury", "private_falsehood", "false_denial", "slander") and (pt.get("Deceitful", 0) <= -10 or pt.get("Honest", 0) >= 8), "false witness"),
        (fid in ("rel_cathar", "rel_sunni") and kind in ("theft", "embezzlement", "extortion", "forestalling"), "unjust gain"),
        (kind == "usury" and fid in ("rel_catholic", "rel_orthodox", "rel_sunni", "rel_cathar"), "usury"), (kind == "church_seized" and fid != "rel_atheism", "sacrilege"),
        (kind in ("bite", "willing_bite_exposure") and fid in _STRICT_MORAL, "drinking mortal blood"), (kind == "apostasy" and fid in _ABRAHAMIC, "forsaking your faith"),
    ) if cond]
    if "adultery" in sins and "an unfaithful tryst" in sins: sins.remove("an unfaithful tryst")
    return tuple(dict.fromkeys(sins)), exempt, kind in ("heresy", "apostasy") and bool((sec_fid and cf_id and rc.tolerance(cf_id, sec_fid) == rc.TOL_ANATHEMA) or (fid == "rel_atheism" and kind == "heresy"))

def evaluate_action(conn, actor_cid: str, action_kind: str, *, target_cid: str | None = None, county_id: str | None = None, place_id: str | None = None, witness_names=(), room_is_public: bool = False, extra: dict | None = None) -> ConscienceFacts:
    ex, kind = dict(extra or {}), _ALIASES.get(str(action_kind or "").strip().lower(), str(action_kind or "").strip().lower())
    f = ConscienceFacts(action_kind=kind, action_label=str(ex.get("action_label") or ""), room_is_public=bool(room_is_public))
    if not kind or kind in _HARMLESS: return f
    from db import crime_actions, deeds, faith_policy, feel_words as fw, fidelity, kin as _kin, lieges, religion_catalog as rc, religion_mechanics as rm, virtues
    ap, tp = _char_profile(conn, actor_cid, ex.get("actor_dict")), (_char_profile(conn, target_cid, ex.get("target_dict")) if target_cid else {})
    f.target_name, f.is_noble, f.oft_guilty = str(ex.get("target_name") or tp.get("name") or ""), bool(ap["is_noble"]), int(ap["oft_guilty"])
    vl = _VERB_LABELS.get(kind)
    if not f.action_label: f.action_label = f"{vl} {f.target_name}" if (vl and f.target_name) else (_jm.CRIMES[kind]["word"] if kind in _jm.CRIMES else kind.replace("_", " "))
    f.own_faith_id, f.own_faith_name, f.secret_faith_id, f.secret_faith_name, co_id, f.county_faith_id, f.church_court_active = _resolve_faith_and_county(conn, actor_cid, ap, county_id, place_id, ex)
    eff_f = f.secret_faith_id or f.own_faith_id
    ss_exempt = bool(ex["same_sex_exempt"]) if ex.get("same_sex_exempt") is not None else bool((eff_f and rc.against_nature_exempt(eff_f)) or (conn is not None and actor_cid and _safe(lambda: deeds.against_nature_exempt_soul(conn, actor_cid), False)))
    excl = {n.strip().lower() for n in (ap["name"], f.target_name) if n and n.strip()}
    f.witness_names = tuple(str(w).strip() for w in (witness_names or ()) if str(w or "").strip() and str(w).strip().lower() not in excl)
    is_int, bound, t_wed, t_sp = kind in _INTIMATE, bool(ex.get("bound_to_target")), bool(ex.get("target_married_other")), list(ex.get("target_spouse_names") or ())
    raw_sp, lv_l, bt_l = [], [], []
    if any(ex.get(k) is not None for k in ("spouses", "lovers", "betrothed")):
        raw_sp = [(it[0], it[1], it[2] if len(it) > 2 else 0, it[3] if len(it) > 3 else 0, it[4] if len(it) > 4 else (_score(conn, "FEAR_OF", actor_cid, it[0], ex) or 0)) for it in ex.get("spouses") or ()]
        lv_l, bt_l = ([(it[1], fw.word("opinion", it[2] if len(it) > 2 else 0)) for it in ex.get(k) or () if not (target_cid and it[0] == target_cid)] for k in ("lovers", "betrothed"))
    elif conn is not None and actor_cid:
        for sid, sn, bk in _safe(lambda: fidelity.bonds_of(conn, actor_cid), ()):
            if bk == "spouse": raw_sp.append((sid, sn, _score(conn, "OPINION_OF", actor_cid, sid, ex) or 0, _score(conn, "ATTRACTION_TO", actor_cid, sid, ex) or 0, _score(conn, "FEAR_OF", actor_cid, sid, ex) or 0))
            elif not (target_cid and sid == target_cid): lv_l.append((sn, fw.word("opinion", _score(conn, "OPINION_OF", actor_cid, sid, ex) or 0)))
        if not bound and target_cid and _one(conn, "MATCH (a:Character {id: $a})-[:CONCUBINE_OF]-(b:Character {id: $b}) RETURN b.id ORDER BY b.id LIMIT 1", {"a": actor_cid, "b": target_cid}): bound = True
        bid = _safe(lambda: rm.betrothed_of(conn, actor_cid))
        if bid and bid != target_cid: bt_l.append(((_one(conn, "MATCH (c:Character {id: $id}) RETURN c.name", {"id": bid}) or ["your betrothed"])[0], fw.word("opinion", _score(conn, "OPINION_OF", actor_cid, bid, ex) or 0)))
        if not bound and target_cid and not t_wed:
            tb = [b for b in _safe(lambda: fidelity.bonds_of(conn, target_cid, exclude=(actor_cid,)), ()) if b[2] == "spouse"]
            if tb: t_wed, t_sp = True, [b[1] for b in tb]
    sp_l = []
    for sid, sn, op, att, fr in raw_sp:
        if target_cid and sid == target_cid: bound = True
        else: sp_l.append((sn, fw.word("opinion", op) + (f", {fw.word('attraction', att)}" if not fw.is_neutral("attraction", att) else ""), _join((["an affair scars the marriage"] if is_int else []) + ([_fear_phrase(fw.word("fear", fr), sn)] if fr >= FEAR_NOTABLE else []))))

    is_kin, is_off, rels = bool(ex.get("is_close_kin")), bool(ex.get("target_is_officer")), ([str(ex["target_relation"])] if ex.get("target_relation") else [])
    if conn is not None and actor_cid and target_cid and actor_cid != target_cid:
        if not is_kin and target_cid in _safe(lambda: _kin.close_kin(conn, actor_cid), ()): is_kin = True
        if _safe(lambda: lieges.liege_of(conn, actor_cid)) == target_cid: rels.append("your liege")
        elif ap.get("serves_cid") == target_cid or ap.get("council_of") == target_cid: rels.append("the lord you serve")
        if not is_off and _safe(lambda: crime_actions.is_officer(conn, tp if tp.get("roles") else target_cid), False): is_off = True
        if _one(conn, "MATCH (a:Character {id: $a})-[:IS_FRIEND]-(b:Character {id: $b}) RETURN b.id ORDER BY b.id LIMIT 1", {"a": actor_cid, "b": target_cid}): rels.append("your friend")
    for cond, tag, lbl in ((bound and kind in _HOSTILE, "spouse", "your spouse"), (is_kin, "kin", "your close kin"), (ex.get("target_is_guest"), "guest", "a guest under your roof"), (is_off and kind in ("assault", "bribery", "murder", "poison", "slight", "treason"), "officer", "an officer of the law")):
        if cond and not any(tag in r for r in rels): rels.append(lbl)
    req_c = str(ex.get("requester_cid") or (target_cid if is_int else "") or "")
    rf = _score(conn, "FEAR_OF", actor_cid, req_c, ex) if (req_c and req_c != actor_cid) else None
    if rf is not None and rf >= FEAR_NOTABLE: f.requester_name, f.requester_fear = str(ex.get("requester_name") or (f.target_name if req_c == target_cid else "them") or "them"), fw.word("fear", rf)

    ifacts = list(ex["intimacy_facts"]) if ex.get("intimacy_facts") is not None else (list(_safe(lambda: deeds.intimacy_facts(conn, actor_cid, target_cid), ())) if (is_int and conn is not None and actor_cid and target_cid) else [])
    ifacts = ([x for x in ifacts if x not in ("married_other", "unwed")] if bound else (ifacts + (["unwed"] if is_int else []))) + (["kin"] if (is_kin or kind == "incest") else []) + (["married_other"] if ((sp_l or t_wed or kind == "adultery") and not bound) else [])
    is_minor = "minor" in ifacts or kind == "child_wrong" or (isinstance(tp.get("age"), int) and tp["age"] <= deeds.CHILD_CRIME_AGE) or (isinstance(ap.get("age"), int) and ap["age"] <= deeds.CHILD_CRIME_AGE and is_int)
    ifacts, ag, tg = list(dict.fromkeys(ifacts + (["minor"] if is_minor else []))), ap["gender"], tp.get("gender") or ""
    same_sex, married_other, unwed, kin_f = bool(ex.get("same_sex") or kind == "against_nature" or (ag and tg and ag.lower() == tg.lower())), "married_other" in ifacts, "unwed" in ifacts, "kin" in ifacts
    lawful = bool((kind in ("murder", "assault") and (ex.get("target_outlaw") or tp.get("outlawed") or (ex.get("lawful_duel") and not ex.get("struck_yielding")) or ex.get("lawful_kill"))) or (kind == "treason" and ex.get("open_feud")) or (is_int and bound and not kin_f and not is_minor) or (kind == "prisoner_sacrificed" and eff_f and rc.doctrine(eff_f, "human_sacrifice", False)))
    if kind == "bite" and ex.get("is_willing"): kind = f.action_kind = "willing_bite_exposure"
    f.lawful_exemption = lawful
    if is_int and not lawful:
        f.spouse_bonds, f.lover_bonds, f.betrothed_bonds = tuple(sp_l), tuple(lv_l), tuple(bt_l)
        sx = ap["sexuality"]
        if kind != "bastardy_finish" and sx: f.orientation_conflict = ("you feel no sexual desire" if sx == "Asexual" else ("you are drawn to women, not men" if (sx == "Heterosexual") == (ag.lower() == "male") else "you are drawn to men, not women") if (ag and tg and not virtues.orientation_ok(sx, ag, tg)) else "")
    if target_cid and (kind in _HOSTILE or kin_f or kind in ("bribery", "bastardy_finish") or ex.get("show_target_feel")):
        f.target_relation = ", ".join(dict.fromkeys(rels))
        f.target_feel = _join([fw.word(fn, sc) for tab, fn in (("OPINION_OF", "opinion"), ("TRUST_OF", "trust"), ("FEAR_OF", "fear")) if not (fn == "fear" and f.requester_fear and req_c == target_cid) for sc in (_score(conn, tab, actor_cid, target_cid, ex),) if sc is not None and (sc >= FEAR_NOTABLE if fn == "fear" else not fw.is_neutral(fn, sc))])
    clergy_cel = bool(ex["clerical_celibate"]) if ex.get("clerical_celibate") is not None else False
    if ex.get("clerical_celibate") is None and eff_f and (rc.get(eff_f).get("clergy") or {}).get("celibate", False):
        cl_d, rl = rc.get(eff_f)["clergy"], {str(r).strip().lower() for r in ap["roles"]}
        mon = {str(cl_d.get(k) or "").lower() for k in ("monastic", "monk", "nun", "prelate") if cl_d.get(k)} | {"monk", "nun", "abbot", "hegumen", "bishop", "metropolitan"}
        clergy_cel = bool(rl & mon) if cl_d["celibate"] == "monastic" else bool((conn is not None and actor_cid and _safe(lambda: rm.is_faith_clergy(conn, actor_cid, eff_f), False)) or (rl & (mon | {str(cl_d.get(k) or "").lower() for k in ("shrine", "parish", "court") if cl_d.get(k)} | {"priest", "chaplain", "archdeacon", "perfect", "perfecta", "elder"})))
    if clergy_cel and (is_int or kind == "clerical_vow_breach") and not bound: f.clerical_vow_breach = True

    crime, forum, lex = "", "", ""
    if not lawful:
        if kind in ("intimacy", "adultery", "fornication", "against_nature", "incest", "child_wrong") or (kind in ("tenderness", "lie_beside") and is_minor):
            if is_minor or kind == "child_wrong": crime, forum = "child_wrong", "secular"
            elif kin_f or kind == "incest": crime, forum = "incest", ("church" if f.church_court_active else "secular")
            elif married_other or kind == "adultery": (crime, forum), lex = (("adultery", "church"), "") if f.church_court_active else (("", ""), "adultery")
            elif unwed or kind in ("fornication", "against_nature"):
                if f.church_court_active: crime, forum = ("fornication" if (kind == "fornication" or not same_sex or ss_exempt) else "against_nature"), "church"
                elif eff_f in _ABRAHAMIC: lex = "same-sex intimacy" if (same_sex and not ss_exempt) else "unwed intimacy"
        elif kind == "heresy": (crime, forum), lex = (("heresy", "church"), "") if f.church_court_active else (("", ""), "holding a hidden faith")
        elif kind == "apostasy":
            heard = bool(ex["apostasy_heard"]) if ex.get("apostasy_heard") is not None else bool(_safe(lambda: faith_policy.apostasy_heard(conn, co_id, actor_cid), True) if (conn is not None and co_id and actor_cid) else True)
            (crime, forum), lex = (("apostasy", "church"), "") if (f.church_court_active and heard) else (("", ""), "changing your faith")
        elif kind == "bribery": (crime, forum) = ("", "") if ex.get("target_is_officer") is False else ("bribery", "secular")
        elif kind in ("struck_yielding", "bite"): crime, forum = ("murder" if ex.get("fatal") else ("assault" if kind == "struck_yielding" else "bite")), "secular"
        elif kind in FORMAL_CRIMES: crime, forum = kind, ("church" if (_jm.CRIMES[kind]["class"] == _jm.CHURCH_CLASS and f.church_court_active) else "secular")
    if crime:
        f.crime_key, f.crime_word, f.forum = crime, _jm.CRIMES[crime]["word"], forum
        if ex.get("secondary_crime") and _jm.spec_or_none(str(ex["secondary_crime"])): f.secondary_crime_word = _jm.CRIMES[str(ex["secondary_crime"])]["word"]
        f.court_name, f.legal_consequences = _consequences(conn, actor_cid, crime, forum, is_noble=f.is_noble, oft=f.oft_guilty, cf_id=f.county_faith_id, v_noble=bool(ex.get("victim_is_noble", tp.get("is_noble", False))), v_rank=str(ex.get("victim_rank_key") or ("officer" if is_off else "")))
    elif lex: f.local_exempt_wrong = lex
    if not lawful:
        f.faith_sins, f_ex, f.secret_faith_exposure = _personal_sins(kind, crime, eff_f, same_sex=same_sex, married_other=married_other, unwed=unwed, kin=kin_f, minor=is_minor, clergy_cel=clergy_cel, guest=bool(ex.get("target_is_guest")), ss_exempt=ss_exempt, cf_id=f.county_faith_id, sec_fid=f.secret_faith_id)
        if f_ex and crime == "fornication": f.faith_exempt_note = f_ex
        dk = str(ex.get("demand_kind") or "").lower()
        deed_k = "" if (kind == "blackmail_comply" and dk not in _BM_NOTES) else _DEED_MAP.get(kind, kind if kind in virtues.DEED_VIRTUES else "")
        _vf = tuple(ifacts) + (("willing",) if kind == "willing_bite_exposure" else ())
        shows, betrays = virtues.deed_virtues_for(deed_k, _vf) if deed_k else ((), ())
        moral_k = ("child_wrong" if is_minor else "incest" if kin_f else "adultery" if married_other else "against_nature" if (same_sex and not ss_exempt) else "fornication" if unwed else "") if is_int else ""
        cands = list(betrays) + [t for k in (kind, crime, moral_k) if k for t in _EXTRA_TRAITS.get(k, ())] + (["Zealous"] if kind == "alcohol" and f.faith_sins else []) + (["Craven"] if (kind in _DANGEROUS or crime in _DANGEROUS) else []) + (["Honest", "Just", "Loyal"] if (kind == "blackmail_comply" and dk in _BM_NOTES) else (["Greedy"] if (kind == "blackmail_comply" and dk == "coin") else []))
        ct = list(dict.fromkeys(t for t in cands if t in set(ap["visible_traits"])))
        cv = [v for v in ap["values"] if v not in ct and (shows or betrays) and virtues.poles_for(v, shows, betrays)[1]]
        if not married_other and not kin_f and ((same_sex and ss_exempt) or (kind in ("intimacy", "fornication", "tenderness", "lie_beside") and eff_f in _NON_STRICT_FAITHS)): ct, cv = [t for t in ct if t != "Zealous"], [v for v in cv if v != "Zealous"]
        f.conflicting_traits, f.conflicting_values = tuple(ct), tuple(dict.fromkeys(cv))
        nw = str((ap.get("soul") or {}).get("never_would") or "").strip()
        tags = {kind, crime} | ({"incest"} if kin_f else set()) | ({"child_wrong"} if is_minor else set()) | ({"adultery"} if married_other else set())
        if nw and any(w in nw.lower() for ks, ws in _NW_RULES if (tags & ks) for w in ws):
            fp, cl = bool(re.match(r"^i\s+would\s+never\b", nw, re.I)), re.sub(r"^(?:i\s+would\s+never|you\s+would\s+never|never)\s+", "", nw, flags=re.I).strip()
            f.never_would_match = re.sub(r"\bmyself\b", "yourself", re.sub(r"\bmy\b", "your", re.sub(r"\bme\b", "you", cl, flags=re.I), flags=re.I), flags=re.I) if (fp and cl) else (cl or nw)

    seen = bool(f.witness_names) or f.room_is_public
    if kind == "public_nudity" and not seen: f.conflicting_traits = f.conflicting_values = (); f.never_would_match = ""
    f.non_crime_notes = tuple(dict.fromkeys(msg for cond, msg in (
        (is_int and not bound and t_wed, f"{f.target_name or 'they'} is wed to {_join(t_sp) if t_sp else 'another'}"),
        (kind in _TABOO_NOTES, _TABOO_NOTES.get(kind, "") + ("; at this sum the church demands a pilgrimage" if (kind == "usury" and ex.get("is_usury_grave")) else "")),
        (kind == "public_nudity" and seen, "stripping bare in company brings open scandal"), (kind == "public_pda" and seen, "open intimacy before onlookers draws scandal"),
        (is_int and seen and not crime and kind in ("intimacy", "adultery", "fornication", "against_nature", "incest"), "doing this in sight of others brings scandal"),
        (kind == "tenderness" and seen and not bound, "a kiss in company invites gossip"), (kind == "lie_beside" and not bound, "sharing a bed unwed invites gossip"),
        (kind == "bastardy_finish" and not bound, "finishing inside risks a child out of wedlock"), (kind == "prisoner_sacrificed" and not lawful, "blood spilled on an altar without warrant brings horror and ruin"),
        (kind == "willing_bite_exposure", "feeding in sight of others exposes the vampire secret" if seen else "secret blood-feeding binds you to a dangerous truth"),
        (kind == "blackmail_comply", _BM_NOTES.get(str(ex.get("demand_kind") or "").lower(), "yielding buys quiet only for now and invites another demand")),
        (kind == "slight" and (is_off or rels), "slapping someone of standing or kin breeds lasting enmity"), (kind == "self_pleasure" and seen, "being caught so in company brings deep shame"),
        (eff_f == "rel_atheism" and kind == "heresy" and not crime, "exposing your unbelief draws suspicion from faithful neighbours"),
        (bool(ex.get("fade_finish_open")) and is_int and not bound and kind != "bastardy_finish", "coupling unwed risks a child out of wedlock"),
    ) if cond and msg))
    return f

def warning_for_action(conn, actor_cid: str, action_kind: str, *, target_cid: str | None = None, county_id: str | None = None, place_id: str | None = None, witness_names=(), room_is_public: bool = False, extra: dict | None = None) -> str:
    return _safe(lambda: render_warning(evaluate_action(conn, actor_cid, action_kind, target_cid=target_cid, county_id=county_id, place_id=place_id, witness_names=witness_names, room_is_public=room_is_public, extra=extra)), "")

def dialogue_tail_warning(conn, *, actor_cid: str, npc: dict | None = None, all_chars=None, menu: dict | None = None, reach_ask: dict | None = None, parley_plot_ask: dict | None = None, order_proposal: dict | None = None, sess=None, place_id: str | None = None, county_id: str | None = None, witness_names=(), room_is_public: bool = False, outcome_directive: str = "") -> str:
    """Handshake-only tail reminder before DYN_CLOSING (returns '' on peaceful / settled turns)."""
    def _run():
        if (outcome_directive and str(outcome_directive).strip()) or not actor_cid: return ""
        m, look = (menu if isinstance(menu, dict) else {}), (lambda c: next((x for x in (all_chars or ()) if isinstance(x, dict) and str(x.get("id") or "") == str(c)), None) if c else None)
        ad, pl, act, tgt, ex, wits, pub = (npc if isinstance(npc, dict) else look(actor_cid)), (place_id or (menu.get("room_id") if isinstance(menu, dict) else "") or ""), "", None, {"actor_dict": npc if isinstance(npc, dict) else look(actor_cid)}, witness_names, room_is_public
        if isinstance(reach_ask, dict) and reach_ask.get("verb"):
            rto = str(reach_ask.get("to") or reach_ask.get("target_cid") or "")
            if not rto or rto == str(actor_cid):
                v, oc = str(reach_ask["verb"]).strip().lower(), str(reach_ask.get("actor_cid") or reach_ask.get("from") or "")
                od = look(oc); on = str(reach_ask.get("actor_name") or (od or {}).get("name") or ""); tgt = oc or None
                ex.update({"target_dict": od, "target_name": on, "requester_cid": oc, "requester_name": on})
                if v in ("be_intimate", "lie_together", "lie_with", "intercourse"): act, ex["fade_finish_open"] = "intimacy", bool(m.get("fade_finish_open") or m.get("finish_choice"))
                elif v in ("lie_beside", "kiss"): act = "lie_beside" if v == "lie_beside" else "tenderness"
                elif v in ("ask_drink", "offer_neck"): act, ex["action_label"] = "willing_bite_exposure", (f"feeding with {on}" if on else "feeding on blood")
                elif v == "loan" and reach_ask.get("rate_pct") != 0:
                    from db import loan_in_person as lip
                    lk = str(reach_ask.get("loan_kind") or reach_ask.get("kind") or "").lower() or (str((_safe(lambda: lip.options(conn, oc, actor_cid), {}) or {}).get("kind") or "").lower() if (conn is not None and oc) else "") or ("burgess" if "Market Warden" in ((ad or {}).get("roles") or ()) else "")
                    if lk == "moneylender" or (not lk and float(reach_ask.get("rate_pct") or 0) > 0): act, ex["is_usury_grave"], ex["action_label"] = "usury", int(reach_ask.get("amount") or 0) >= 1200, "lending at interest"
                elif v == "give_item" and _ALCOHOL_RE.search(str(reach_ask.get("item_name") or "")): act, ex["action_label"] = "alcohol", f"accepting {str(reach_ask['item_name']).lower()}"
        elif (isinstance(parley_plot_ask, dict) and str(parley_plot_ask.get("to") or "") == str(actor_cid)) or m.get("answer_plot"):
            p_src = parley_plot_ask if (isinstance(parley_plot_ask, dict) and str(parley_plot_ask.get("to") or "") == str(actor_cid)) else None
            rc_ctx = p_src or (getattr(sess, "recruit_ctx", None) if sess is not None else None) or (m["answer_plot"] if isinstance(m.get("answer_plot"), dict) else {})
            plot = rc_ctx.get("plot") if isinstance(rc_ctx, dict) else None
            if not isinstance(plot, dict) and conn is not None and isinstance(rc_ctx, dict) and rc_ctx.get("plot_id"): from db import plots; plot = _safe(lambda: plots.get_plot(conn, str(rc_ctx["plot_id"])), {}) or {}
            plot = plot or {}; pk, pa = str(plot.get("kind") or "").lower(), str(plot.get("aim") or "").lower()
            if not (pa == "feud" and int(plot.get("secrecy") if plot.get("secrecy") is not None else 80) == 0):
                job = str((rc_ctx or {}).get("job") or ""); act = ("poison" if (pk == "kill" and (pa == "poison" or job == "food")) else "murder" if pk == "kill" else "embezzlement" if (pk == "undermine" and pa == "skim") else "slander" if (pk == "undermine" and pa == "slander") else "treason")
                tgt = str(plot.get("target_id") or (rc_ctx or {}).get("target_id") or "") or None; td = look(tgt)
                tn = str((rc_ctx or {}).get("target_name") or (td or {}).get("name") or ((_one(conn, "MATCH (c:Character {id: $id}) RETURN c.name", {"id": tgt}) or [""])[0] if tgt else ""))
                rq = str((rc_ctx or {}).get("from") or (rc_ctx or {}).get("recruiter_id") or plot.get("leader_id") or ""); rqn = str((look(rq) or {}).get("name") or (m["answer_plot"].get("asker", "") if isinstance(m.get("answer_plot"), dict) else ""))
                if p_src and p_src.get("whispered"): wits, pub = (), False
                ex.update({"target_dict": td, "target_name": tn, "secondary_crime": "treason" if act in ("poison", "murder", "embezzlement", "slander") else "", "requester_cid": rq, "requester_name": rqn, "show_target_feel": True, "action_label": f"joining the plot against {tn}" if tn else "joining this plot"})
        elif isinstance(m.get("blackmail_put"), dict) and m["blackmail_put"].get("id") and m["blackmail_put"].get("can_comply") is not False:
            from db import blackmail as _bm
            bm, dk = m["blackmail_put"], str(m["blackmail_put"].get("demand_kind") or "")
            if not dk and conn is not None: rec = _safe(lambda: _bm.get_demand(conn, str(bm["id"])), {}) or {}; dk = str(rec.get("demand_kind") or rec.get("kind") or "")
            fc, fn = str(bm.get("from_cid") or ""), str(bm.get("from_name") or ""); act, tgt = "blackmail_comply", fc or None
            ex.update({"target_dict": look(fc), "target_name": fn, "requester_cid": fc, "requester_name": fn, "demand_kind": dk, "action_label": f"yielding to {fn}'s demand" if fn else "yielding to the demand"})
        elif isinstance(m.get("testimony"), dict) and m["testimony"].get("options"):
            import dialogue_dynamic_ext as ddx
            ty, opts, blk = m["testimony"], m["testimony"]["options"], str(m["testimony"].get("block") or "")
            at_moot, ks = bool(ty.get("at_moot") or ddx.DYN_TESTIFY_AT_MOOT in blk), {o.get("kind") for o in opts if isinstance(o, dict)}
            if ddx.DYN_TESTIFY_TELL_WELL in blk or ddx.DYN_TESTIFY_TELL_POORLY in blk or "cover" in ks or any(str(o.get("id") or "").startswith("cover") for o in opts if isinstance(o, dict)) or ty.get("suborned") or ty.get("bought") or ("confess" in ks and bool({"deny", "dont_know", "cover"} & ks)):
                act, ex["at_moot"], ex["action_label"] = ("perjury" if at_moot else "private_falsehood"), at_moot, ("swearing false testimony" if at_moot else "giving a false answer")
        elif isinstance(m.get("put_to"), dict) and m["put_to"].get("true") is True: act, ex["action_label"] = "false_denial", "denying what you did"
        elif m.get("fade_finish_open") or m.get("finish_choice"):
            pts = [p for p in ((m.get("pose") or {}).get("partners") or ()) if str(p) != str(actor_cid)]
            pc = str(pts[0]) if pts else str((m.get("offer_to_me") or {}).get("from") or ""); pd = look(pc); pn = str((pd or {}).get("name") or "")
            act, tgt = "bastardy_finish", pc or None; ex.update({"target_dict": pd, "target_name": pn, "action_label": f"finishing inside {pn}" if pn else "finishing inside them"})
        elif isinstance(order_proposal, dict):
            raw = str(order_proposal.get("action_kind") or order_proposal.get("crime") or order_proposal.get("do") or "").strip().lower(); mp = _ALIASES.get(raw, raw)
            mapped = mp if (mp in FORMAL_CRIMES or mp in _TABOO_NOTES or mp == "prisoner_sacrificed") else (str(order_proposal.get("unlawful_kind") or "oath_breaking") if order_proposal.get("unlawful") else "")
            if mapped:
                tgt, oc, act = (str(order_proposal.get("target_cid") or order_proposal.get("who_cid") or "") or None), str(order_proposal.get("from_cid") or order_proposal.get("by_cid") or ""), mapped
                ex.update({"target_dict": look(tgt), "target_name": str(order_proposal.get("who_name") or ""), "requester_cid": oc, "requester_name": str(order_proposal.get("by_name") or (look(oc) or {}).get("name") or ""), "action_label": str(order_proposal.get("action_label") or "")})
        return warning_for_action(conn, actor_cid, act, target_cid=tgt, county_id=county_id, place_id=pl, witness_names=wits, room_is_public=pub, extra=ex) if act else ""
    return _safe(_run, "")
