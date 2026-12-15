"""Secrets that two people share, and memories that agree with the secret.

Three laws, all from live play on the same soul — the player's twin, Sarra:

  * A SECRET WITH TWO PEOPLE IN IT BELONGS TO BOTH. The Whispers page told
    the lord he had lain with his sister; the sister knew nothing whatever
    about it. THE SERVER now picks the second soul, before enrichment, in
    `assign_secret_partners` — the model is told the name rather than left to
    choose it (left free, it once picked a one-year-old sister). Both souls
    get a `secret_partner`, and `write_secret_pair_edges` writes the graph's
    half.
  * ...AND ONLY EVER ONE. A soul is in exactly one of these scandals: an `or`
    fallback onto an already-taken partner once let one man be two people's
    secret, so his prose named one lover while his first lover's prose still
    named him. A two-way trait with no legal candidate is DROPPED rather than
    shipped — an affair in the chronicle and nothing in the graph is worse
    than no affair.
  * ...AND NEVER THE LORD'S FRIEND OR RIVAL (hartsvale, 2026-09-29: his
    forge-chosen rival Gerd was drawn as his Incestuous lover and the dossier
    called her both). The draw passes over his circle while anyone else is
    eligible; when nobody else is, the secret he chose wins and the bond is
    struck. No secret pair is ever written IS_RIVAL.
  * A MEMORY MUST NOT CORROBORATE A SECRET THE DICE NEVER DEALT.
    _guard_secret swaps a faith secret for a grounded stand-in, but the
    memories are written in the same breath and agreed with the secret it
    replaced — so Sarra ended up with a canned "I cannot read" secret AND a
    long-term memory of finding a cross and praying in Latin. Two halves of
    one soul disagreeing on the page.

Pure functions only: no world, no LLM, no graph. Run it directly —

    backend\\.venv\\Scripts\\python.exe backend\\db\\shared_secret_probe.py
"""
import os
import sys

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))
os.environ.setdefault("SOVEREIGN_NO_LLM", "1")

PASSED, FAILED = [], []


def check(name, cond, detail=""):
    (PASSED if cond else FAILED).append(name)
    print(("PASS " if cond else "FAIL ") + name
          + (f"\n       {detail}" if detail and not cond else ""))


from db import population_engine as pe  # noqa: E402


class _C:
    def __init__(self, cid, name, gender, secret="", **kw):
        self.id, self.name, self.gender = cid, name, gender
        self.secret = secret
        self.secret_religion_id = None
        self.religion_id = "rel_norse"
        self.hidden_traits = []
        self.age = 24
        self.gen_dead = False
        self.sexuality = "Heterosexual"
        self.attractions = {}
        for k, v in kw.items():
            setattr(self, k, v)


class _Realm:
    def __init__(self, chars):
        self.characters = [{"char": c} for c in chars]
        self.secret_pairs = []


def _assign(chars, parent_map=None, spouse_pairs=None, player_id=None):
    """Run the real partner pass over a synthetic house."""
    realm = _Realm(chars)
    return pe.assign_secret_partners(realm, parent_map or {},
                                     spouse_pairs or [], player_id=player_id)


def _sib(a, b, parent_map):
    """Give two souls the same parents, which is what closely_related reads."""
    parent_map.setdefault(a.id, []).extend(["fa", "mo"])
    parent_map.setdefault(b.id, []).extend(["fa", "mo"])


# ---------------------------------------------------------------------------
print("\n--- 1: the DICE pick the second soul, and they are a legal one ---")

# Incestuous: kin, of age, and someone he would seek at all.
_owen = _C("p", "Owen Blackmoor", "Male", hidden_traits=["Incestuous"])
_sarra = _C("s", "Sarra Blackmoor", "Female", hidden_traits=["Sterile"])
_pm = {}
_sib(_owen, _sarra, _pm)
_pairs, _dropped = _assign([_owen, _sarra], _pm)
check("an Incestuous soul is given a partner",
      len(_pairs) == 1, str((_pairs, _dropped)))
check("...and it is the kinswoman",
      getattr(_owen, "secret_partner", {}).get("id") == "s",
      str(getattr(_owen, "secret_partner", None)))
check("...and SHE is pointed back at him — both sides, or the graph lies",
      getattr(_sarra, "secret_partner", {}).get("id") == "p",
      str(getattr(_sarra, "secret_partner", None)))
check("...and the trait he keeps is the one the pair records",
      _pairs[0][2] == "Incestuous" and "Incestuous" in _owen.hidden_traits,
      str(_pairs))
check("...and SHE receives the trait too, in addition to her own",
      "Incestuous" in (getattr(_sarra, "hidden_traits", None) or [])
      and "Sterile" in (getattr(_sarra, "hidden_traits", None) or []),
      str(getattr(_sarra, "hidden_traits", None)))
check("...and the pair carries one `since` both souls agree on",
      isinstance(getattr(_owen, "secret_partner", {}).get("since"), int)
      and _owen.secret_partner.get("since") == _sarra.secret_partner.get("since"),
      str((getattr(_owen, "secret_partner", None), getattr(_sarra, "secret_partner", None))))

# A CHILD IS NOT A PARTNER. Left to itself the model chose a one-year-old.
_owen2 = _C("p", "Owen", "Male", hidden_traits=["Incestuous"])
_babe = _C("s", "Sarra", "Female", age=1)
_pm2 = {}
_sib(_owen2, _babe, _pm2)
_p2, _d2 = _assign([_owen2, _babe], _pm2)
check("an under-age kinswoman is no candidate at all",
      _p2 == [] and getattr(_babe, "secret_partner", None) is None, str(_p2))
check("...so the trait goes rather than shipping half a scandal",
      "Incestuous" not in _owen2.hidden_traits and len(_d2) == 1, str(_d2))

# THE GAP IN YEARS COUNTS (2026-09-22). The player has no attraction scores
# (the matrix loop skips him), so the sort was uuid order and a mother
# forty-four years older stood level with a twin: drawn one time in three,
# read by the lord as "always the mother". Across every holder id the twin
# must win — the mother is a candidate only when no near-age kin exists.
_mother_wins = 0
for _n in range(30):
    _lord = _C(f"lord{_n}", "Owen", "Male", age=20, hidden_traits=["Incestuous"])
    _twin = _C(f"twin{_n}", "Sarra", "Female", age=20)
    _mum = _C(f"mum{_n}", "Thordis", "Female", age=64)
    _pm4 = {_lord.id: [_mum.id, "fa"], _twin.id: [_mum.id, "fa"]}
    _assign([_lord, _twin, _mum], _pm4)
    if getattr(_lord, "secret_partner", {}).get("id") == _mum.id:
        _mother_wins += 1
check("a mother forty-four years older never beats a twin, whatever the id",
      _mother_wins == 0, f"mother drawn {_mother_wins}/30")
_lord5 = _C("p", "Owen", "Male", age=20, hidden_traits=["Incestuous"])
_mum5 = _C("m", "Thordis", "Female", age=64)
_pm5 = {_lord5.id: [_mum5.id, "fa"]}
_assign([_lord5, _mum5], _pm5)
check("...but with no near-age kin she is still the one candidate",
      getattr(_lord5, "secret_partner", {}).get("id") == "m",
      str(getattr(_lord5, "secret_partner", None)))

# SEXUALITY IS A GATE BOTH WAYS.
_owen3 = _C("p", "Owen", "Male", hidden_traits=["Incestuous"],
            sexuality="Homosexual")
_sarra3 = _C("s", "Sarra", "Female")
_pm3 = {}
_sib(_owen3, _sarra3, _pm3)
_p3, _d3 = _assign([_owen3, _sarra3], _pm3)
check("a man who would not seek her is not paired with her",
      _p3 == [], str(_p3))
check("...and the trait is dropped, not shipped partnerless",
      "Incestuous" not in _owen3.hidden_traits, str(_owen3.hidden_traits))

# Against Nature wants the same sex and NOT kin (that deed is Incestuous).
_edric = _C("a", "Edric", "Male", hidden_traits=["Against Nature"],
            sexuality="Homosexual")
_wulf = _C("b", "Wulfric", "Male", sexuality="Homosexual")
_p4, _d4 = _assign([_edric, _wulf])
check("Against Nature pairs two men of the same sex",
      len(_p4) == 1 and _p4[0][2] == "Against Nature", str((_p4, _d4)))

# ROUND 6: the partner is like Incestuous's — one who holds it MAKES the other.
# Those already inclined first; a Heterosexual pick is made Bisexual; never an
# asexual soul.
_an1 = _C("an1", "Edric", "Male", hidden_traits=["Against Nature"], sexuality="Bisexual")
_het = _C("het", "Aldo", "Male", sexuality="Heterosexual")
_bi = _C("bi", "Brand", "Male", sexuality="Bisexual", age=50)
_p4b, _ = _assign([_an1, _het, _bi])
check("an Against Nature holder takes a soul already inclined before a "
      "Heterosexual one (even one twenty years nearer his age)",
      _p4b and _p4b[0][1] == "bi", str(_p4b))
_an2 = _C("an2", "Edric", "Male", hidden_traits=["Against Nature"], sexuality="Homosexual")
_het2 = _C("het2", "Aldo", "Male", sexuality="Heterosexual")
_ace = _C("ace", "Cola", "Male", sexuality="Asexual")
_p4c, _ = _assign([_an2, _het2, _ace])
check("...with none inclined, a Heterosexual man is taken and MADE Bisexual "
      "(the sheet must agree with the deed), and given the trait",
      _p4c and _p4c[0][1] == "het2" and _het2.sexuality == "Bisexual"
      and "Against Nature" in _het2.hidden_traits, str((_p4c, _het2.sexuality)))
check("...and an asexual soul is never his partner",
      getattr(_ace, "secret_partner", None) is None, str(getattr(_ace, "secret_partner", None)))
# Agnes Smith's case (the user, round 6): her partner is WED, so the affair is
# adultery and BOTH hold Adulterer.
_agnes = _C("ag", "Agnes Smith", "Female", hidden_traits=["Against Nature"],
            sexuality="Homosexual")
_mary = _C("ma", "Mary", "Female", sexuality="Bisexual")
_mhus = _C("mh", "Hugh", "Male")
_p4d, _ = _assign([_agnes, _mary, _mhus], None, [("ma", "mh"), ("mh", "ma")])
check("an Against Nature pair where the partner is WED makes BOTH Adulterers "
      "(the adultery law)",
      _p4d and "Adulterer" in _agnes.hidden_traits and "Adulterer" in _mary.hidden_traits,
      str((_p4d, _agnes.hidden_traits, _mary.hidden_traits)))
check("...and an unwed Against Nature pair adds no Adulterer",
      "Adulterer" not in _edric.hidden_traits and "Adulterer" not in _wulf.hidden_traits,
      str((_edric.hidden_traits, _wulf.hidden_traits)))

# An adulterer needs a marriage to betray, and the third party is not the wife.
_hus = _C("h", "Hugh", "Male", hidden_traits=["Adulterer"])
_wife = _C("w", "Edith", "Female")
_other = _C("o", "Aelfgyth", "Female")
_p5, _d5 = _assign([_hus, _wife, _other], None, [("h", "w"), ("w", "h")])
check("an Adulterer is paired with someone who is NOT his wife",
      len(_p5) == 1 and _p5[0][1] == "o", str(_p5))

_lonely = _C("h", "Hugh", "Male", hidden_traits=["Adulterer"])
_p6, _d6 = _assign([_lonely, _C("w", "Edith", "Female")])
check("an Adulterer with no marriage to betray loses the trait",
      _p6 == [] and "Adulterer" not in _lonely.hidden_traits, str(_d6))

# ---------------------------------------------------------------------------
print("\n--- 2: a soul is in exactly ONE of these ---")
# The `or` fallback onto a taken soul made one man two people's secret: the
# second assignment overwrote his pointer, so his prose named one lover while
# his first lover's prose still named him.
_a1 = _C("a1", "Owen", "Male", hidden_traits=["Incestuous"])
_a2 = _C("a2", "Leofric", "Male", hidden_traits=["Incestuous"])
_only = _C("s1", "Sarra", "Female")
_pm7 = {}
_sib(_a1, _only, _pm7)
_sib(_a2, _only, _pm7)
_p7, _d7 = _assign([_a1, _a2, _only], _pm7)
check("only ONE pair is made when two brothers share the one kinswoman",
      len(_p7) == 1, str(_p7))
check("...and the second brother loses the trait rather than sharing her",
      len(_d7) == 1, str(_d7))
_holders = [c for c in (_a1, _a2) if getattr(c, "secret_partner", None)]
check("...so exactly one brother holds a partner", len(_holders) == 1,
      str([getattr(c, "secret_partner", None) for c in (_a1, _a2)]))
check("...and hers names him back, not the other",
      getattr(_only, "secret_partner", {}).get("id") == _holders[0].id,
      str(getattr(_only, "secret_partner", None)))

_dup = _C("d", "Owen", "Male", hidden_traits=["Incestuous", "Adulterer"])
_kin = _C("k", "Sarra", "Female")
_wf = _C("wf", "Edith", "Female")
_third = _C("t3", "Aelfgyth", "Female")
_pm8 = {}
_sib(_dup, _kin, _pm8)
_p8, _d8 = _assign([_dup, _kin, _wf, _third], _pm8,
                   [("d", "wf"), ("wf", "d")])
check("TWO two-way traits on one soul yield one secret, not two",
      len(_p8) == 1, str(_p8))
# THE ADULTERY LAW (drama arcs round 5): he is wed to Edith, so his affair
# with his kinswoman IS adultery — his Adulterer is kept (the pair is its
# deed, no second affair is dealt) and she is given Adulterer too.
check("...and, being WED, he keeps Adulterer: the incest pair is his adultery "
      "(the law), and no second pair is dealt for it",
      sorted(_dup.hidden_traits) == ["Adulterer", "Incestuous"]
      and "Adulterer" in (_kin.hidden_traits or []), str((_dup.hidden_traits, _kin.hidden_traits)))
_dup2 = _C("d2", "Owen", "Male", hidden_traits=["Incestuous", "Adulterer"])
_kin2 = _C("k2", "Sarra", "Female")
_third2 = _C("t4", "Aelfgyth", "Female")
_pm8b = {}
_sib(_dup2, _kin2, _pm8b)
_p8b, _d8b = _assign([_dup2, _kin2, _third2], _pm8b)
check("...while UNWED, the second scandal is dropped from his sheet",
      len(_p8b) == 1 and _dup2.hidden_traits == ["Incestuous"],
      str((_p8b, _dup2.hidden_traits)))

# The player is never quietly written into somebody's scandal.
_npc = _C("n", "Owen", "Male", hidden_traits=["Incestuous"])
_pc = _C("pc", "The Lord", "Female")
_pm9 = {}
_sib(_npc, _pc, _pm9)
_p9, _d9 = _assign([_npc, _pc], _pm9, player_id="pc")
check("the PLAYER is never dealt as somebody's secret partner",
      _p9 == [] and getattr(_pc, "secret_partner", None) is None, str(_p9))

check("a soul with no two-way trait is left entirely alone",
      _assign([_C("x", "Wat", "Male"), _C("y", "Alditha", "Female")])
      == ([], []))

# ---------------------------------------------------------------------------
print("\n--- 2b: the lord's secret is never his forge-chosen friend or rival ---")
# hartsvale-41f890 (2026-09-29): assign_player_bonds chose his triplet sister
# Gerd as his RIVAL (opinion <= -50); assign_secret_partners then drew her as
# his Incestuous lover and write_secret_pair_edges floored her opinion to -20.
# The dossier called her rival AND lover, "cool toward you".
import contextlib  # noqa: E402
import io  # noqa: E402


def _row(c, **flags):
    r = {"char": c, "met": True, "is_rival": False, "is_friend": False, "is_crush": False}
    r.update(flags)
    return r


def _circle_assign(chars, parent_map, player_id, bonds, rmap=None, extra=None):
    realm = _Realm(chars)
    realm.player_bonds = list(bonds)
    if extra is not None:
        realm.gen_met_extra = list(extra)
    buf = io.StringIO()
    with contextlib.redirect_stdout(buf):
        pairs, dropped = pe.assign_secret_partners(realm, parent_map, [],
                                                   player_id=player_id,
                                                   relationships_map=rmap)
    return realm, pairs, dropped, buf.getvalue()


def _house(n=0, sister=True):
    """The lord (Incestuous), his twin Gerd, and (sister=True) an older sister
    Aud — all children of one couple."""
    lord = _C(f"L{n}", "Aethelstan", "Male", age=20, hidden_traits=["Incestuous"])
    gerd = _C(f"G{n}", "Gerd", "Female", age=20)
    kin = [lord, gerd]
    if sister:
        kin.append(_C(f"A{n}", "Aud", "Female", age=23))
    pm = {}
    for c in kin:
        pm.setdefault(c.id, []).extend(["fa", "mo"])
    return lord, gerd, kin, pm


# (a) Another kinswoman will do: Gerd, his RIVAL, is passed over. A house
#     whose unbonded draw lands on Gerd, so the redraw is what is tested.
_hn = next((n for n in range(200, 260)
            if (lambda h: (_circle_assign(h[2], h[3], h[0].id, []),
                           h[0].secret_partner.get("id") == h[1].id)[1])(_house(n))), None)
check("a house exists whose unbonded draw lands on the twin", _hn is not None)
_lord, _gerd, _kin, _pm = _house(_hn if _hn is not None else 0)
_rm = {_gerd.id: [_row(_lord, is_rival=True)], _lord.id: [_row(_gerd)]}
_rz, _pz, _dz, _out = _circle_assign(_kin, _pm, _lord.id,
                                     [(_gerd.id, "rival", "Gerd")], _rm)
check("the lord's forge-chosen RIVAL is not drawn while another kinswoman is eligible",
      len(_pz) == 1 and _lord.secret_partner.get("id") == f"A{_hn}", str((_pz, _out)))
check("...and his rival keeps her bond and her payload flag",
      _rz.player_bonds == [(_gerd.id, "rival", "Gerd")]
      and _rm[_gerd.id][0]["is_rival"] is True, str((_rz.player_bonds, _rm[_gerd.id])))

# (b) She is the ONLY eligible soul: the secret he chose wins, the bond goes.
for _kind in ("rival", "friend"):
    _lord, _gerd, _kin, _pm = _house(1, sister=False)
    _flag = "is_rival" if _kind == "rival" else "is_friend"
    _rm = {_gerd.id: [_row(_lord, **{_flag: True})], _lord.id: [_row(_gerd, **{_flag: True})]}
    _rz, _pz, _dz, _out = _circle_assign(
        _kin, _pm, _lord.id,
        [(_gerd.id, _kind, "Gerd"), ("x9", "lover", "Maud")], _rm,
        extra=[(_gerd.id, _kind, "Gerd")])
    check(f"his only eligible kinswoman, his {_kind.upper()}, is still his secret — the scandal is kept",
          len(_pz) == 1 and not _dz and _lord.secret_partner.get("id") == _gerd.id
          and "Incestuous" in _lord.hidden_traits, str((_pz, _dz)))
    check(f"...and the {_kind} bond is struck from the record (his other bonds stand)",
          _rz.player_bonds == [("x9", "lover", "Maud")], str(_rz.player_bonds))
    check(f"...and the payload's {_flag} is cleared both ways",
          _rm[_gerd.id][0][_flag] is False and _rm[_lord.id][0][_flag] is False,
          str((_rm[_gerd.id][0], _rm[_lord.id][0])))
    check(f"...and a pick from the other court keeps her place, now as his lover",
          _rz.gen_met_extra == [(_gerd.id, "lover", "Gerd")], str(_rz.gen_met_extra))
    check(f"...and the strike is said in the gen log",
          "bond is struck" in _out and "Gerd" in _out, _out)

# (c) A draw that never lands in his circle is exactly today's.
_moved = 0
_tried = 0
for _n in range(40):
    _l1, _g1, _k1, _pm1 = _house(100 + _n)
    _circle_assign(_k1, _pm1, _l1.id, [])
    _base = _l1.secret_partner.get("id")
    _other = next(c for c in _k1[1:] if c.id != _base)
    _l2, _g2, _k2, _pm2 = _house(100 + _n)
    _circle_assign(_k2, _pm2, _l2.id, [(_other.id, "rival", _other.name)])
    _tried += 1
    if _l2.secret_partner.get("id") != _base:
        _moved += 1
check(f"a rival the draw would not have landed on changes nothing ({_tried} houses)",
      _moved == 0, f"{_moved} partners moved")

# (c2) Generation outranks the bond: when the only other soul is a mother
#      thirty years older, the rival twin keeps the secret and the rival bond
#      is struck — the redraw never hands it to the far-older kin ("always the
#      oldest", 09-22).
_lord = _C("L7", "Aethelstan", "Male", age=20, hidden_traits=["Incestuous"])
_gerd = _C("G7", "Gerd", "Female", age=20)
_mum = _C("M7", "Agnes", "Female", age=50)
_pm = {"L7": ["F7", "M7"], "G7": ["F7", "M7"]}
_rz, _pz, _dz, _out = _circle_assign([_lord, _gerd, _mum], _pm, _lord.id,
                                     [(_gerd.id, "rival", "Gerd")])
check("with only a far-older mother besides her, his rival twin keeps the secret "
      "and the rival bond is struck",
      _lord.secret_partner.get("id") == "G7" and _rz.player_bonds == []
      and "bond is struck" in _out, str((_lord.secret_partner, _rz.player_bonds, _out)))

# (d) Only friends and rivals: a forge-chosen LOVER may be his secret too.
_lord, _gerd, _kin, _pm = _house(2, sister=False)
_rz, _pz, _dz, _out = _circle_assign(_kin, _pm, _lord.id, [(_gerd.id, "lover", "Gerd")])
check("his forge-chosen LOVER may be his secret partner, and that bond stands",
      _lord.secret_partner.get("id") == _gerd.id
      and _rz.player_bonds == [(_gerd.id, "lover", "Gerd")], str((_pz, _rz.player_bonds)))

# (e) An NPC's secret is no business of the lord's circle.
_npc = _C("N3", "Osric", "Male", age=20, hidden_traits=["Incestuous"])
_sis = _C("S3", "Gerd", "Female", age=20)
_pm = {"N3": ["fa", "mo"], "S3": ["fa", "mo"]}
_rm = {"S3": [_row(_npc, is_rival=True, is_friend=True)], "N3": [_row(_sis, is_rival=True)]}
_rz, _pz, _dz, _out = _circle_assign([_npc, _sis], _pm, "LORD",
                                     [("S3", "rival", "Gerd")], _rm)
check("an NPC's secret may be with the lord's rival; her bond to HIM stands",
      _npc.secret_partner.get("id") == "S3"
      and _rz.player_bonds == [("S3", "rival", "Gerd")], str((_pz, _rz.player_bonds)))
check("...but no secret pair keeps an is_rival flag toward each other (the graph writes none)",
      _rm["S3"][0]["is_rival"] is False and _rm["N3"][0]["is_rival"] is False
      and _rm["S3"][0]["is_friend"] is True,
      str((_rm["S3"][0], _rm["N3"][0])))

# (f) The insert-time writers keep a secret pair out of IS_RIVAL — pinned on
#     the source, since insert_into_db needs a whole forge to run.
import inspect  # noqa: E402
_ins = inspect.getsource(pe.insert_into_db)
check("insert_into_db knows the secret pairs before any bond is written",
      "_secret_pair_set" in _ins
      and _ins.index("_secret_pair_set = ") < _ins.index("for _cb_a, _cb_b, _cb_kind"))
check("...and the court rivalry, the lord's organic friend/rival and the NPC "
      "rival writers each skip a secret pair",
      _ins.count("in _secret_pair_set") >= 3, str(_ins.count("in _secret_pair_set")))

# ---------------------------------------------------------------------------
print("\n--- 3: memories must not corroborate an undealt faith ---")


def _guarded(mems, **kw):
    soul = _C("s", "Sarra", "Female", **kw)
    data = {"long_term_memories": [{"summary": m} for m in mems],
            "edge_memories": []}
    n = pe.guard_memories(soul, data)
    return n, [m["summary"] for m in data["long_term_memories"]]

_n, _kept = _guarded([
    "I found a cross among my mother's things and prayed over it in Latin.",
    "I secretly prayed alone where none could see, and told no one.",
    "Father taught me to set a snare in the west wood when I was nine.",
    "We gave thanks to Odin at the stone before the sailing.",
    "I keep a hidden tally of the grain the reeve never counted.",
])
check("the Latin-and-a-cross memory is dropped (a faith she was not dealt)",
      _n >= 1 and not any("Latin" in k for k in _kept), str(_kept))
check("...so is concealed prayer with no dealt secret faith",
      not any("secretly prayed" in k for k in _kept), str(_kept))
check("...but her OWN faith's devotion survives",
      any("Odin" in k for k in _kept), str(_kept))
check("...and a hidden secular secret is not a faith and survives",
      any("grain" in k for k in _kept), str(_kept))
check("...and ordinary life is untouched",
      any("snare" in k for k in _kept), str(_kept))

_n2, _kept2 = _guarded([
    "I heard mass every Sunday that winter and prayed in Latin with the rest.",
    "I was christened in the abbey at Michaelmas.",
    "I secretly kept a Norse rune under my pillow where none could see.",
], religion_id="rel_catholic")
check("an openly Catholic soul keeps mass, Latin and her christening",
      _n2 == 1 and len(_kept2) == 2, str(_kept2))
check("...and loses only the faith she does NOT hold",
      not any("rune" in k for k in _kept2), str(_kept2))

_n3, _kept3 = _guarded(
    ["I prayed in secret to Odin where none could see, and told no one."],
    religion_id="rel_catholic", secret_religion_id="rel_norse")
check("a soul the dice DID deal a secret faith keeps her hidden observance",
      _n3 == 0 and len(_kept3) == 1, str(_kept3))

_n4, _kept4 = _guarded(
    ["I made the old rites in secret and prayed to no god a priest would name."],
    hidden_traits=["Witch"])
check("a Witch is exempt — the faith words ARE her dealt drama",
      _n4 == 0 and len(_kept4) == 1, str(_kept4))

# ---------------------------------------------------------------------------
print("\n--- 4: a replaced secret, and the LIST the column now holds ---")
_soul = _C("x", "Godwin", "Male", age=30)
_data = {"secret": "I have prayed to the Christ in secret since I was a boy.",
         "long_term_memories": [], "edge_memories": []}
_before = _data["secret"]
_stand_in = pe._guard_secret(_soul, _before)
check("the faith secret is still replaced", _stand_in != _before)
check("...and the stand-in names no faith he was never dealt",
      pe._memory_betrays_faith(
          _stand_in, pe._alien_faith_rx(_soul.religion_id, None),
          False) is None,
      str(_stand_in))

# _apply_enrichment writes the LIST shape now (db/secret_store.py) — guarded prose
# first, then wrapped, so the guard still sees exactly one string.
from db import secret_store as _sec  # noqa: E402
_ap = _C("ap", "Godwin", "Male", age=30, hidden_traits=["Adulterer"])
_ap.secret_partner = {"id": "her", "name": "Edith", "trait": "Adulterer"}
pe._apply_enrichment(_ap, {"secret": "I have kept a second household at "
                                     "Wenlock since the year of the comet."})
_entries = _sec.load(_ap.secret)
check("the column holds ONE entry in the list shape", len(_entries) == 1,
      str(_ap.secret))
check("...whose kind is the two-way trait it grew from",
      _entries and _entries[0]["kind"] == "Adulterer", str(_entries))
check("...and whose `with` is the partner the dice chose",
      _entries and _entries[0]["with"] == "her", str(_entries))
check("...and the prose survives intact",
      "Wenlock" in _sec.joined(_ap.secret), str(_ap.secret))

_empty = _C("ep", "Wat", "Male", age=30)
pe._apply_enrichment(_empty, {"secret": ""})
check("a soul the model gave no secret stays FALSY, as the readers expect",
      _empty.secret == "" and _sec.texts(_empty.secret) == [],
      repr(_empty.secret))

_legacy = "I owe eleven shillings to a horse-trader two valleys over."
check("a world forged BEFORE the list still reads as one secret",
      _sec.texts(_legacy) == [_legacy], str(_sec.texts(_legacy)))

# ---------------------------------------------------------------------------
print("\n--- 5: nobody is quietly made Catholic ---")
# "Default everyone to Catholic for now" sat in Realm.add and made every soul
# who arrived without an explicit faith a Catholic, whatever the world was.
# Their enrichment then wrote them Catholic secrets and Catholic memories
# that the guard could not object to — it WAS their faith. Part of "it keeps
# happening" was never a model error at all.
_realm = pe.Realm()
_realm.default_religion_id = "rel_norse"


class _Bare:
    def __init__(self):
        self.religion_id = None
        self.roles = []


_b = _Bare()
_realm.add(_b)
check("a soul added with no faith takes the REALM's faith",
      _b.religion_id == "rel_norse", str(_b.religion_id))

_keep = _Bare()
_keep.religion_id = "rel_jewish"
_realm.add(_keep)
check("...and a soul who HAS one keeps it",
      _keep.religion_id == "rel_jewish", str(_keep.religion_id))

check("Realm carries a default_religion_id at all",
      hasattr(pe.Realm(), "default_religion_id"))

import inspect  # noqa: E402
_add_src = inspect.getsource(pe.Realm.add)
# Rome survives only as the last resort for a Realm built outside the
# generator; what must never come back is the UNCONDITIONAL assignment.
check("...and the realm's own faith is what add() consults",
      "self.default_religion_id" in _add_src)
check("...so Catholic is a last resort, not the rule",
      'char.religion_id = "rel_catholic"\n' not in _add_src)

# ---------------------------------------------------------------------------
print("\n--- 6: the prompt does not SELL a faith secret ---")
# The model takes encouragement better than prohibition, so praising a
# secret faith as "the strongest secret of all" did more work than the ban
# that followed it. Both rules now carry one flat conditional line.
# The PROMPT lines only — the comments above them quote the old wording on
# purpose, to record what was removed and why.
_rules = [ln for ln in inspect.getsource(pe).split("\n")
          if ("secret: Revolve it" in ln or "secret: revolve it around" in ln
              # rule 5 opens by deferring to 5c (secret_deed) since 2026-10-20
              or "rule 5c governs. Otherwise revolve it" in ln)]
check("both secret rules were found", len(_rules) == 2, str(len(_rules)))
for _phrase in ("strongest secret of all", "best secret of all",
                "it damns them", "BROKEN response"):
    check(f"no rule sells or scolds with {_phrase!r}",
          not any(_phrase in r for r in _rules))
check("...and each states the condition plainly instead",
      all("ONLY when the profile carries a 'secret_faith' field" in r
          for r in _rules))
check("...and each points at the ordinary human secrets we DO want",
      all("ordinary and human" in r for r in _rules))

# ---------------------------------------------------------------------------
print("\n--- 7: the lord's incest partner is dealt BEFORE a secret lover's child ---")
# 2026-09-30: his Incestuous partner may be the other parent of a SECRET
# lover's child (db/lover_child.py), so deal_lord_incest_first deals her
# before the child picks, through the full pass's own code; the full pass
# then records the pair in his own place (`predealt`). Every other world
# calls nothing.
import random as _random  # noqa: E402
import types as _types  # noqa: E402


def _lc_pp(known="secret", preset="custom"):
    return _types.SimpleNamespace(
        family_preset=preset,
        family_custom={"children": 1, "child_parents": ["lover"],
                       "lover_child_known": known})


def _two_stage(kin, pm, lord, pp):
    realm = _Realm(kin)
    realm.player_bonds = []
    buf = io.StringIO()
    with contextlib.redirect_stdout(buf):
        pre = pe.deal_lord_incest_first(realm, lord, pp, pm, [], None)
        pre_partner = dict(lord.secret_partner) if getattr(lord, "secret_partner", None) else None
        pairs, dropped = pe.assign_secret_partners(realm, pm, [], player_id=lord.id,
                                                   predealt=pre)
    return realm, pre, pre_partner, pairs, dropped


_same, _n_houses = 0, 40
for _n in range(_n_houses):
    _l1, _g1, _k1, _pm1 = _house(300 + _n)
    _r1, _p1, _d1, _o1 = _circle_assign(_k1, _pm1, _l1.id, [])
    _l2, _g2, _k2, _pm2 = _house(300 + _n)
    _r2, _pre2, _pp2, _p2, _d2 = _two_stage(_k2, _pm2, _l2, _lc_pp())
    if (_p1 == _p2 and _d1 == _d2 and _l1.secret_partner == _l2.secret_partner
            and _pp2 == _l2.secret_partner and _r2.secret_pairs == _p2
            and [c.hidden_traits for c in _k1] == [c.hidden_traits for c in _k2]
            and _pre2 == set(_p2)):
        _same += 1
check(f"pre-dealt then recorded: the SAME partner, pairs, drops and traits as the "
      f"full pass alone ({_same}/{_n_houses} houses)", _same == _n_houses)

_lord, _gerd, _kin, _pm = _house(400)
_r, _pre, _ppd, _pairs, _dr = _two_stage(_kin, _pm, _lord, _lc_pp())
check("...the pair is recorded ONCE, the partner's Incestuous trait appended once",
      len(_pairs) == 1 and _r.secret_pairs == _pairs
      and sum(1 for c in _kin for t in c.hidden_traits if t == "Incestuous") == 2,
      str((_pairs, [c.hidden_traits for c in _kin])))

for _label, _ppx, _traits in (
        ("no lover's child", _lc_pp(preset="random"), ["Incestuous"]),
        ("a PUBLIC lover's child", _lc_pp("public"), ["Incestuous"]),
        # Two-way traits are dealt in a fixed order since 2026-11-22
        # (_TWO_WAY_ORDER: Incestuous first, whatever the click order), so
        # "Incestuous not his FIRST two-way trait" now means he lacks it.
        ("Adulterer his first two-way trait", _lc_pp(), ["Adulterer", "Against Nature"]),
        ("a Sterile lord", _lc_pp(), ["Incestuous", "Sterile"])):
    _lord, _gerd, _kin, _pm = _house(410)
    _lord.hidden_traits = list(_traits)
    _r = _Realm(_kin)
    _r.player_bonds = []
    _random.seed(77)
    _before = _random.getstate()
    _buf = io.StringIO()
    with contextlib.redirect_stdout(_buf):
        _pre = pe.deal_lord_incest_first(_r, _lord, _ppx, _pm, [], None)
    check(f"{_label}: nothing is dealt early (a no-op)",
          _pre == set() and getattr(_lord, "secret_partner", None) is None
          and _lord.hidden_traits == _traits and _r.secret_pairs == [],
          str((_pre, getattr(_lord, "secret_partner", None))))
    check(f"{_label}: ...and the global rng is untouched", _random.getstate() == _before)

_lord, _gerd, _kin, _pm = _house(420)
_random.seed(78)
_before = _random.getstate()
_r = _Realm(_kin)
_r.player_bonds = []
with contextlib.redirect_stdout(io.StringIO()):
    _pre = pe.deal_lord_incest_first(_r, _lord, _lc_pp(), _pm, [], None)
check("a secret lover's child: the early deal draws nothing from the global rng",
      _pre and _random.getstate() == _before)

# No kin of age: the early deal drops nothing; the full pass drops it, as ever.
_lone = _C("LL", "Lone Lord", "Male", age=20, hidden_traits=["Incestuous"])
_kid = _C("LK", "Little Sister", "Female", age=9)
_pml = {"LL": ["fa", "mo"], "LK": ["fa", "mo"]}
_r = _Realm([_lone, _kid])
_r.player_bonds = []
with contextlib.redirect_stdout(io.StringIO()):
    _pre = pe.deal_lord_incest_first(_r, _lone, _lc_pp(), _pml, [], None)
check("no second soul: the EARLY deal leaves his trait for the full pass",
      _pre == set() and _lone.hidden_traits == ["Incestuous"])
with contextlib.redirect_stdout(io.StringIO()):
    _pl, _dl = pe.assign_secret_partners(_r, _pml, [], player_id=_lone.id, predealt=_pre)
check("...which drops it by its own path, as before",
      _pl == [] and _dl == [("Lone Lord", "Incestuous")] and _lone.hidden_traits == [],
      str((_pl, _dl)))

# The payload: the lord's pre-dealt partner keeps no rival/friend flag, both ways,
# even though the flags were re-set between the early deal and the full pass.
_lord, _gerd, _kin, _pm = _house(430, sister=False)
_rm = {_gerd.id: [_row(_lord)], _lord.id: [_row(_gerd)]}
_r = _Realm(_kin)
_r.player_bonds = []
with contextlib.redirect_stdout(io.StringIO()):
    _pre = pe.deal_lord_incest_first(_r, _lord, _lc_pp(), _pm, [], _rm)
    _rm[_gerd.id][0]["is_rival"] = True       # the +/-80 sweep, after the deal
    _rm[_lord.id][0]["is_friend"] = True
    pe.assign_secret_partners(_r, _pm, [], player_id=_lord.id,
                              relationships_map=_rm, predealt=_pre)
check("the full pass clears the pre-dealt pair's rival/friend flags in its own place",
      not _rm[_gerd.id][0]["is_rival"] and not _rm[_lord.id][0]["is_friend"],
      str((_rm[_gerd.id][0], _rm[_lord.id][0])))

# ---------------------------------------------------------------------------
print("\n--- 8: the lord's scandal partner is never Homely or Hideous ---")
# User, 2026-09-30: "the player's taste should also include excluding homely
# and ugly (hideous) from the selection though ... that's on them rather than
# something we do in world gen". The one lover gate (_player_lover_matches)
# binds his scandal too, tastes set or blank; an NPC holder's does not.


def _looks_house(n, looks, tastes=None, holder_is_lord=True):
    lord = _C(f"UL{n}", "Unlovely Lord", "Male", age=24, hidden_traits=["Incestuous"])
    ugly = _C(f"UU{n}", "Plain Sister", "Female", age=24, physical_traits=[looks])
    fair = _C(f"UF{n}", "Fair Sister", "Female", age=24, physical_traits=[])
    pm = {}
    _sib(lord, ugly, pm)
    pm[fair.id] = ["fa", "mo"]
    r = _Realm([lord, ugly, fair])
    if tastes is not None:
        r.player_tastes = tastes
    with contextlib.redirect_stdout(io.StringIO()):
        pe.assign_secret_partners(r, pm, [], player_id=lord.id if holder_is_lord else "someone")
    return lord, ugly, fair


for _looks in ("Homely", "Hideous"):
    for _tastes, _tl in ((None, "blank tastes"), ({"age_min": 18, "age_max": 40}, "tastes set")):
        _ug = [_n for _n in range(24)
               if (getattr(_looks_house(_n, _looks, _tastes)[0], "secret_partner", None)
                   or {}).get("id") == f"UU{_n}"]
        _fr = sum(1 for _n in range(24)
                  if (getattr(_looks_house(_n, _looks, _tastes)[0], "secret_partner", None)
                      or {}).get("id") == f"UF{_n}")
        check(f"{_looks}, {_tl}: his scandal partner is the fair sister, never the "
              f"{_looks.lower()} one (24 lords)", not _ug and _fr == 24, f"{_ug} / {_fr}")
    # ...and an NPC holder of the same house still draws her (the gate is his).
    _npc_ug = sum(1 for _n in range(24)
                  if (getattr(_looks_house(_n, _looks, None, holder_is_lord=False)[0],
                              "secret_partner", None) or {}).get("id") == f"UU{_n}")
    check(f"{_looks}: an NPC holder's partner may still be the {_looks.lower()} sister",
          _npc_ug > 0, str(_npc_ug))
    # Only she is kin: under the best-fit fallback (2026-09-30, commit 6176d09)
    # she IS dealt — the lord has no other candidate, so she is ranked best.
    # An only kinswoman who is Homely or Hideous is still dealt; the looks gate
    # only excludes her when someone else passes the strict check.
    _lone = _C("UL-lone", "Lone Lord", "Male", age=24, hidden_traits=["Incestuous"])
    _only = _C("UU-lone", "Only Sister", "Female", age=24, physical_traits=[_looks])
    _pmo = {}
    _sib(_lone, _only, _pmo)
    with contextlib.redirect_stdout(io.StringIO()):
        _pl, _dl = pe.assign_secret_partners(_Realm([_lone, _only]), _pmo, [],
                                             player_id=_lone.id)
    check(f"{_looks}: his only kinswoman is {_looks.lower()} -> she is still dealt as his partner (best-fit fallback)",
          len(_pl) == 1 and getattr(_only, "secret_partner", {}).get("id") == _lone.id
          and getattr(_lone, "secret_partner", {}).get("id") == _only.id, str((_pl, _dl)))

print(f"\n{len(PASSED)} passed, {len(FAILED)} failed")
if FAILED:
    print("FAILED:")
    for f in FAILED:
        print("  - " + f)
sys.exit(1 if FAILED else 0)
