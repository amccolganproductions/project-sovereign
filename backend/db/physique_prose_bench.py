"""LIVE BENCH: how often does the RAW model output put a body-part word on the
wrong part, per prompt variant?  (Run as a script. NOT a probe: the name has no
"probe" in it on purpose, because run_probes.discover_probe_files picks up every
backend/db file whose name contains that word.)

WHY.  World-gen writes every soul's physical_description with a live LLM that is
handed the soul's mechanical body line (physique.describe_physique, bust and seat
dropped) as CANON.  On a played world 7 of 46 written descriptions put a body-part
word on the wrong part -- five times "narrow" landing on the hips or shoulders
(sheet "narrow waist ... average hips" written "narrow hips"; a trim waist and
average hips written "her hips are narrow").  physique.reconcile_prose_to_sheet
already corrects that mechanically after the write.  This bench MEASURES how often
the raw output needs that guard, per prompt variant, so a prompt can be chosen on
counts.  The guard is only a DETECTOR here: its corrected text is never used.

WHAT IS REAL.  The request is built and sent by population_engine._whole_soul_call
itself (the production per-soul path: _build_profile -> whole_soul_user ->
whole_soul_system -> chat.completions.create with the production model name,
temperature, max_tokens, response_format, timeout and extra_body).  The bench only
hands it (a) a synthetic MockCharacter, (b) a thin client that forwards the request
untouched and remembers the raw completion text, and (c) for the variants, edited
ADULT_FIELD_RULES text, or (V2) a stand-in for population_engine._physique_line.
Nothing in product code is changed on disk.

RESULT (2026-09-29, 40 souls x 2 runs each, gemma-4-26B): V0 17/80 souls with a
wrong-part word (13 of 30 lean builds), V1 0/80, V2 3/80, V3 3/80. V1's sentence IS
NOW PRODUCTION TEXT (population_engine.ADULT_FIELD_RULES rule 2 and main.py's
copy), so today's "V0" measures V1 and today's "V1" inserts it twice; to re-measure
the OLD baseline, take that sentence out of both copies first. V1 also raised "cm"
quoting from 20% to 91% of descriptions and "average" from 0.8 to 1.4 per
description (both judged acceptable: the sheet gives centimetres, and the line's
averages are now said).

VARIANTS (rule 2 of ADULT_FIELD_RULES, exact string replacement, each anchor
asserted to occur exactly once so a drifted prompt fails loudly):
  V0  baseline, unchanged (run twice, V0a and V0b, to show run-to-run noise)
  V1  a sentence inserted after "adding only small texture it does not contradict."
      saying each named part carries the word the line gives THAT part
  V2  V1 AND the physique line handed over as labelled pairs
  V3  baseline, with "as plainly and briefly as the shoulders, never dwelt on."
      replaced by a version that asks for each of the five parts once, with its word

RUN (from the worktree or the main checkout; needs llama-server on :8080 with 2 slots;
use the MAIN checkout's interpreter):
    backend/.venv/Scripts/python.exe backend/db/physique_prose_bench.py --out-dir <dir>
Useful flags: --dry (build prompts, print variant diffs and the soul sample, no LLM),
--souls 80 (widen the sample), --limit 6 (smoke test), --variants V0a,V1,V2,V3,V0b.
"""
import argparse
import collections
import concurrent.futures as cf
import datetime
import difflib
import hashlib
import json
import math
import os
import random
import re
import sys
import threading
import time
import types
import urllib.request

_DB = os.path.dirname(os.path.abspath(__file__))
_BACKEND = os.path.dirname(_DB)
if _BACKEND not in sys.path:
    sys.path.insert(0, _BACKEND)  # script mode: `from db import X` resolves

for _s in (sys.stdout, sys.stderr):
    if hasattr(_s, "reconfigure"):
        # model prose carries curly quotes and dashes; a cp1252 console would
        # otherwise die on the first one
        _s.reconfigure(encoding="utf-8", errors="replace")

from db import physique as phys                      # noqa: E402
from db import generator                             # noqa: E402
from db import population_engine as pe               # noqa: E402

LLAMA = "http://127.0.0.1:8080"

# The five parts the physique line names with a scale word. The guard also knows
# chest and feet; the model is never told either (not in the line), so a "fix" on
# them is reported apart and is not a wrong-part word in the sense measured here.
SCORED = ("shoulders", "arms", "waist", "hips", "legs")

# --- the variants ---------------------------------------------------------------

ANCHOR_V1 = "adding only small texture it does not contradict."
INSERT_V1 = (" Every body part the physique line names carries the word the line gives "
             "THAT part, and no other: a part the line calls average is said as average "
             "or left unsaid, a word the line gave one part is never moved to another, "
             "and no part's shape is guessed from the build, the weight or the age.")
ANCHOR_V3 = "as plainly and briefly as the shoulders, never dwelt on."
NEW_V3 = ("as plainly as the shoulders, never dwelt on. Say the shoulders, arms, waist, "
          "hips and legs each once, each with the word the line gives it, average included.")

DEFAULT_RUNS = ("V0a", "V1", "V2", "V3", "V0b")


def _swap_once(text, old, new):
    n = text.count(old)
    if n != 1:
        raise RuntimeError(
            f"prompt anchor found {n} times, expected exactly once: {old!r}. "
            "ADULT_FIELD_RULES has drifted; re-point the bench's anchor.")
    return text.replace(old, new, 1)


def variant_rules(key, base):
    """The ADULT_FIELD_RULES text for variant `key` (V0/V1/V2/V3)."""
    if key == "V0":
        return base
    if key in ("V1", "V2"):
        return _swap_once(base, ANCHOR_V1, ANCHOR_V1 + INSERT_V1)
    if key == "V3":
        return _swap_once(base, ANCHOR_V3, NEW_V3)
    raise ValueError(key)


def run_key(name):
    """'V0a' / 'V0b' -> 'V0'; 'V2' -> 'V2'."""
    return name[:2]


# --- the labelled-pairs line (V2) -----------------------------------------------

_STOP = {"a", "an", "and", "built", "cm", "kg"}


def pairs_line(sheet, sex, age, cid, physical_traits):
    """describe_physique(..., bust_and_seat=False) re-expressed as labelled pairs.

    Built from describe_physique_parts (so the hair, beard, eyes, face, marks and
    the age gating of the lower body are the product's own) and the sheet. The bust
    and the buttocks are dropped exactly as bust_and_seat=False drops them. The
    example shape: 'build: lean; height: 169 cm; weight: 65 kg | shoulders: average
    | arms: average | waist: narrow | hips: average | legs: proportionate | hair: ...'
    """
    parts = phys.describe_physique_parts(sheet, sex, age, cid, physical_traits)
    if not sheet:
        return ""
    out = []

    m = re.match(r"^(?P<shape>\S+?)-built(?:, (?P<h>\d+) cm and (?P<w>\S+) kg)?$", parts["build"])
    if not m:
        raise RuntimeError(f"unparsed build segment {parts['build']!r}")
    bits = [f"build: {m.group('shape')}"]
    if m.group("h"):
        bits.append(f"height: {m.group('h')} cm")
        bits.append(f"weight: {m.group('w')} kg")
    out.append("; ".join(bits))

    for seg in (parts["torso"], parts["lower_body"]):
        for piece in [s for s in seg.split(", ") if s]:
            if piece.endswith(" bust") or piece.endswith(" buttocks"):
                continue
            word, noun = piece.rsplit(" ", 1)
            out.append(f"{noun}: {word}")

    for piece in [s for s in parts["head"].split(", ") if s]:
        piece = re.sub(r"^(?:an?)\s+", "", piece)
        if piece.endswith(" hair"):
            out.append("hair: " + piece[:-len(" hair")])
        elif piece == "balding":
            out.append("hair: balding")
        elif piece.endswith(" eyes"):
            out.append("eyes: " + piece[:-len(" eyes")])
        elif piece.endswith(" face"):
            out.append("face: " + piece[:-len(" face")])
        else:
            out.append("facial hair: " + piece)

    for m2 in re.finditer(r"\ban?\s+(.+?)\s+(nose|mouth|jaw)\b", parts["face_marks"]):
        out.append(f"{m2.group(2)}: {m2.group(1)}")

    line = " | ".join(out)
    _check_pairs_cover(sheet, sex, age, cid, physical_traits, line)
    return line


def _check_pairs_cover(sheet, sex, age, cid, physical_traits, line):
    """Every word the flowing line carries must be somewhere in the pairs line."""
    flat = phys.describe_physique(sheet, sex, age, cid, physical_traits, bust_and_seat=False)
    have = set(re.findall(r"[a-z0-9]+", line.lower()))
    miss = [w for w in re.findall(r"[a-z0-9]+", flat.lower())
            if w not in _STOP and w not in have]
    if miss:
        raise RuntimeError(f"pairs line for {cid} lost words {miss}: {line!r} vs {flat!r}")


# --- the souls -------------------------------------------------------------------

_NAMES = {
    "Male": ("Aelfric", "Godwin", "Osric", "Leofric", "Wulfstan", "Edric", "Hugh",
             "Ranulf", "Osbern", "Thurstan", "Cnut", "Alwin", "Baldwin", "Sweyn"),
    "Female": ("Aelfgifu", "Godgifu", "Edith", "Matilda", "Wynflaed", "Hild", "Emma",
               "Aldith", "Sunniva", "Ealdgyth", "Leofrun", "Cwenild", "Agatha", "Beatrice"),
}
# neutral surnames: nothing that hints at a build or a trade
_SURNAMES = ("Ashdown", "Marlow", "Thornley", "Wickham", "Fenwick", "Holt", "Redmayne",
             "Coleby", "Harcourt", "Tunstall", "Brayford", "Elmsley", "Stanmore", "Whitcombe")

LEAN_SHAPES = ("slight", "lean")
HEAVY_SHAPES = ("stocky", "stout", "broad")


def _build_candidate(k):
    sex = "Male" if k % 2 == 0 else "Female"
    rng = random.Random(f"prosebench-soul:{k}")
    age = rng.randint(20, 58)
    name = f"{rng.choice(_NAMES[sex])} {rng.choice(_SURNAMES)}"
    noble = rng.random() < 0.25
    # generate_character draws from the GLOBAL random: seed it per soul so the
    # sample is identical on every run and in every process
    random.seed(f"prosebench-mock:{k}")
    ch = generator.generate_character(name, age, sex, is_noble=noble)
    ch.id = f"bench-{k}"
    ch.religion_id = "rel_catholic"
    ch.physical_traits = []      # no face_flaws / Strong / Frail: the sheet is the test
    sheet = phys.roll_physique(ch.id, sex, age, [], visible_traits=ch.visible_traits,
                               religion_id="rel_catholic", roles=[], is_noble=noble)
    ch.physique = json.dumps(sheet)
    return {"k": k, "cid": ch.id, "sex": sex, "age": age, "char": ch, "sheet": sheet}


def _tags(p):
    return {("shape", p.get("body_shape")), ("fat", p.get("body_fat")),
            ("sh", p.get("shoulders")), ("wa", p.get("waist")), ("hi", p.get("hips")),
            ("ar", p.get("arms")), ("le", p.get("legs")),
            ("wh", p.get("waist"), p.get("hips")),
            ("sw", p.get("shoulders"), p.get("waist"))}


def _class_of(p):
    if p.get("body_shape") in LEAN_SHAPES or p.get("body_fat") == "gaunt":
        return "lean"
    if p.get("body_shape") in HEAVY_SHAPES or p.get("body_fat") == "stout-fat":
        return "heavy"
    return "avg"


def _pick_coverage(cands, n, quota):
    """n candidates: `quota` lean-class and `quota` heavy-class first, then greedy
    on the rarest not-yet-covered (build, waist, hips, shoulders, ...) values."""
    freq = collections.Counter(t for c in cands for t in _tags(c["sheet"]))
    weight = {t: 1.0 / f for t, f in freq.items()}
    chosen, covered = [], set()

    def gain(c):
        return sum(weight[t] for t in _tags(c["sheet"]) if t not in covered)

    def take(c):
        chosen.append(c)
        covered.update(_tags(c["sheet"]))

    for cls in ("lean", "heavy"):
        for _ in range(quota):
            pool = [c for c in cands if c not in chosen and _class_of(c["sheet"]) == cls]
            if not pool:
                break
            take(max(pool, key=lambda c: (gain(c), -c["k"])))
    while len(chosen) < n:
        pool = [c for c in cands if c not in chosen]
        take(max(pool, key=lambda c: (gain(c), -c["k"])))
    return chosen


def build_souls(n, pool_total=None):
    """n adult souls (n/2 Male, n/2 Female, ages 20-58), chosen from a pool of
    rolled candidates for the widest coverage of the body values. Deterministic."""
    pool_total = pool_total or max(200, 5 * n)
    cands = [_build_candidate(k) for k in range(pool_total)]
    quota = max(3, int(round(0.35 * (n // 2))))
    chosen = []
    for sex in ("Male", "Female"):
        chosen += _pick_coverage([c for c in cands if c["sex"] == sex], n // 2, quota)
    chosen.sort(key=lambda c: c["k"])
    return chosen


def sheet_brief(p):
    return (f"{p.get('body_shape')}/{p.get('body_fat')} sh={p.get('shoulders')} "
            f"ar={p.get('arms')} wa={p.get('waist')} hi={p.get('hips')} le={p.get('legs')}")


def is_risky(p):
    """The configuration behind the reported errors: a waist word ('narrow' or
    'trim') beside hips that are NOT narrow, or narrow shoulders."""
    return (p.get("waist") in ("narrow", "trim") and p.get("hips") != "narrow") \
        or p.get("shoulders") == "narrow"


# --- the request -----------------------------------------------------------------

class Tap:
    """A client stand-in around the real OpenAI client. Forwards every request
    untouched; remembers, per thread, the request and the raw completion text."""

    def __init__(self, real):
        self._real = real
        self.last = threading.local()
        self.chat = types.SimpleNamespace(
            completions=types.SimpleNamespace(create=self._create))

    def _create(self, **kw):
        self.last.req = kw
        resp = self._real.chat.completions.create(**kw)
        ch = resp.choices[0]
        msg = ch.message
        self.last.raw = (msg.content or "") or (getattr(msg, "reasoning_content", "") or "")
        self.last.finish = ch.finish_reason
        self.last.tokens = getattr(getattr(resp, "usage", None), "completion_tokens", None)
        return resp


def call_soul(soul, rules, tap):
    """One production whole-soul call. Returns a record; never raises."""
    tap.last.req = tap.last.raw = tap.last.finish = tap.last.tokens = None
    entry = {"char": soul["char"], "role": None, "relation": None}
    t0 = time.time()
    err = data = None
    try:
        data = pe._whole_soul_call(tap, entry, {}, rules, False)
    except Exception as exc:  # noqa: BLE001 -- a failed call is a datum, not a crash
        err = f"{type(exc).__name__}: {exc}"
    dt = time.time() - t0
    desc = data.get("physical_description") if isinstance(data, dict) else None
    return {
        "cid": soul["cid"], "sex": soul["sex"], "age": soul["age"], "sheet": soul["sheet"],
        "valid": isinstance(desc, str) and bool(desc.strip()),
        "json_ok": data is not None,
        "error": err, "raw": tap.last.raw, "desc": desc if isinstance(desc, str) else None,
        "finish": tap.last.finish, "tokens": tap.last.tokens, "secs": round(dt, 2),
        "_req": tap.last.req,
    }


# --- scoring ---------------------------------------------------------------------

_NAMED = {
    "shoulders": r"\bshoulders?\b(?!-length)|\bshouldered\b|-shouldered\b",
    "arms": r"\barms?\b|-armed\b",
    "waist": r"\bwaists?\b(?!-length)|-waisted\b",
    "hips": r"\bhips?\b|-hipped\b",
    "legs": r"\blegs?\b|-legged\b",
}
_SENT = re.compile(r"(?<=[.!?])\s+")


def score(rec):
    """Fill rec with the guard's findings (detector only) and parts named."""
    rec["fixes"], rec["bad_sentences"], rec["named"] = [], [], []
    desc = rec.get("desc")
    if not rec["valid"]:
        return rec
    fixed, fixes = phys.reconcile_prose_to_sheet(desc, rec["sheet"])
    sheet = rec["sheet"]
    for f, was, now in fixes:
        others = {g: sheet.get(g) for g in SCORED if g != f}
        words = re.findall(phys._P_ADJ, was, re.IGNORECASE)
        moved_from = sorted(g for g, v in others.items()
                            if v and any(w.lower() == v for w in words))
        rec["fixes"].append({
            "field": f, "was": was, "now": now, "words": len(words) or 1,
            "scored": f in SCORED, "moved_from": moved_from,
            "narrow": "narrow" in was.split(),
        })
    a, b = _SENT.split(desc), _SENT.split(fixed)
    if len(a) == len(b):
        rec["bad_sentences"] = [x for x, y in zip(a, b) if x != y]
    rec["named"] = [p for p, rx in _NAMED.items() if re.search(rx, desc, re.IGNORECASE)]
    return rec


def fisher_two_sided(a, n1, b, n2):
    """Two-sided Fisher exact p for a/n1 against b/n2."""
    k, total = a + b, n1 + n2
    if total == 0:
        return 1.0

    def pr(x):
        return math.comb(n1, x) * math.comb(n2, k - x) / math.comb(total, k)

    lo, hi = max(0, k - n2), min(n1, k)
    p0 = pr(a)
    return min(1.0, sum(pr(x) for x in range(lo, hi + 1) if pr(x) <= p0 * (1 + 1e-9)))


def summarise(recs, wall):
    n = len(recs)
    valid = [r for r in recs if r["valid"]]
    scored = [(r, [f for f in r["fixes"] if f["scored"]]) for r in valid]
    bad = [(r, fx) for r, fx in scored if fx]
    all_fx = [f for _r, fx in scored for f in fx]
    unseen = [f for r in valid for f in r["fixes"] if not f["scored"]]
    return {
        "n": n, "valid": len(valid), "invalid": n - len(valid),
        "json_bad": sum(1 for r in recs if not r["json_ok"]),
        "souls_bad": len(bad), "fix_runs": len(all_fx),
        "fix_words": sum(f["words"] for f in all_fx),
        "moved": sum(1 for f in all_fx if f["moved_from"]),
        "narrow": sum(1 for f in all_fx if f["narrow"]),
        "unseen_fixes": len(unseen),
        "unseen_souls": len({r["cid"] for r in valid
                             for f in r["fixes"] if not f["scored"]}),
        "mean_named": (sum(len(r["named"]) for r in valid) / len(valid)) if valid else 0.0,
        "risky_bad": sum(1 for r, _ in bad if is_risky(r["sheet"])),
        "risky_n": sum(1 for r in valid if is_risky(r["sheet"])),
        "safe_bad": sum(1 for r, _ in bad if not is_risky(r["sheet"])),
        "safe_n": sum(1 for r in valid if not is_risky(r["sheet"])),
        "mean_secs": (sum(r["secs"] for r in recs) / n) if n else 0.0,
        "wall": wall,
    }


# --- the run ---------------------------------------------------------------------

def wait_llama(timeout=120):
    t0 = time.time()
    while True:
        try:
            with urllib.request.urlopen(LLAMA + "/health", timeout=5) as r:
                if json.loads(r.read().decode()).get("status") == "ok":
                    return True
        except Exception:  # noqa: BLE001
            pass
        if time.time() - t0 > timeout:
            return False
        time.sleep(2)


def server_props():
    try:
        with urllib.request.urlopen(LLAMA + "/props", timeout=5) as r:
            p = json.loads(r.read().decode())
        return {"total_slots": p.get("total_slots"),
                "n_ctx": p.get("default_generation_settings", {}).get("n_ctx"),
                "model": p.get("model_alias")}
    except Exception as exc:  # noqa: BLE001
        return {"error": str(exc)}


def _messages_for(soul, rules, physique_fn):
    """The exact messages _whole_soul_call would send for this soul, built with a
    tap that answers nothing (used by --dry and for the saved prompt records)."""
    saved = pe._physique_line
    if physique_fn is not None:
        pe._physique_line = physique_fn
    try:
        box = {}

        class _Stop(Exception):
            pass

        def _create(**kw):
            box["req"] = kw
            raise _Stop()

        dummy = types.SimpleNamespace(
            chat=types.SimpleNamespace(completions=types.SimpleNamespace(create=_create)))
        try:
            pe._whole_soul_call(dummy, {"char": soul["char"], "role": None, "relation": None},
                                {}, rules, False)
        except _Stop:
            pass
        return box["req"]
    finally:
        pe._physique_line = saved


def _v2_physique_line(char):
    """Stand-in for population_engine._physique_line: the same sheet, the same
    arguments, the labelled-pairs shape."""
    return pairs_line(phys.get_physique(getattr(char, "physique", "")), char.gender,
                      char.age, getattr(char, "id", None),
                      getattr(char, "physical_traits", None))


def physique_fn_for(key):
    return _v2_physique_line if key == "V2" else None


def run_variant(name, souls, base_rules, client, workers, sink):
    key = run_key(name)
    rules = variant_rules(key, base_rules)
    pfn = physique_fn_for(key)
    tap = Tap(client)
    saved = pe._physique_line
    if pfn is not None:
        pe._physique_line = pfn
    recs = []
    t0 = time.time()
    try:
        with cf.ThreadPoolExecutor(max_workers=workers) as ex:
            futs = [ex.submit(call_soul, s, rules, tap) for s in souls]
            for fut in cf.as_completed(futs):
                rec = score(fut.result())
                req = rec.pop("_req", None)
                rec["run"] = name
                if req and not any(r.get("_prompt_saved") for r in recs):
                    rec["_prompt_saved"] = True
                    sink({"type": "prompt", "run": name, "cid": rec["cid"],
                          "messages": req.get("messages"),
                          "params": {k: v for k, v in req.items() if k != "messages"}})
                sink({"type": "result", **{k: v for k, v in rec.items() if k != "_prompt_saved"}})
                recs.append(rec)
                nfix = sum(1 for f in rec["fixes"] if f["scored"])
                print(f"  {name} {rec['cid']:<10} {rec['secs']:>5.1f}s "
                      f"{'ok ' if rec['valid'] else 'BAD'} wrong-part={nfix}"
                      f"{'  ' + rec['error'][:80] if rec['error'] else ''}", flush=True)
    finally:
        pe._physique_line = saved
    recs.sort(key=lambda r: souls_index[r["cid"]])
    return recs, time.time() - t0


souls_index = {}


def fmt_table(rows, header):
    widths = [max(len(str(x)) for x in col) for col in zip(header, *rows)]
    line = "  ".join(str(h).ljust(w) for h, w in zip(header, widths))
    out = [line, "  ".join("-" * w for w in widths)]
    for r in rows:
        out.append("  ".join(str(x).ljust(w) for x, w in zip(r, widths)))
    return "\n".join(out)


def report(results, walls, souls):
    names = list(results)
    sums = {nm: summarise(results[nm], walls[nm]) for nm in names}
    header = ["run", "n", "souls>=1 wrong", "fix runs", "words", "moved", "narrow",
              "unseen(chest/feet)", "bad JSON/desc", "mean parts named", "wall s"]
    rows = []
    for nm in names:
        s = sums[nm]
        rows.append([nm, s["n"], f"{s['souls_bad']}/{s['valid']}", s["fix_runs"],
                     s["fix_words"], s["moved"], s["narrow"],
                     f"{s['unseen_fixes']} in {s['unseen_souls']} souls",
                     f"{s['invalid']}", f"{s['mean_named']:.2f} of 5", f"{s['wall']:.0f}"])
    print("\n=== RESULTS (wrong-part words = guard fixes on shoulders/arms/waist/hips/legs) ===")
    print(fmt_table(rows, header))
    print("  moved = the wrong word is the sheet's word for ANOTHER part; "
          "narrow = the wrong run contains 'narrow'")

    base = [nm for nm in names if run_key(nm) == "V0"]
    if base and len(names) > len(base):
        bk = sum(sums[b]["souls_bad"] for b in base)
        bn = sum(sums[b]["valid"] for b in base)
        bf = sum(sums[b]["fix_runs"] for b in base)
        print(f"\n=== VS POOLED BASELINE ({'+'.join(base)}: {bk}/{bn} souls, {bf} fix runs) ===")
        print("  Fisher exact, two-sided, on souls with >=1 wrong-part word "
              "(unpaired; small samples, informational only)")
        for nm in names:
            if run_key(nm) == "V0":
                continue
            s = sums[nm]
            print(f"  {nm}: {s['souls_bad']}/{s['valid']} vs {bk}/{bn}  "
                  f"p={fisher_two_sided(s['souls_bad'], s['valid'], bk, bn):.3f}   "
                  f"fix runs {s['fix_runs']} vs {bf} over {len(base)} run(s)")

    print("\n=== WHERE THE ERRORS FALL ===")
    rrows = []
    for nm in names:
        s = sums[nm]
        rrows.append([nm, f"{s['risky_bad']}/{s['risky_n']}", f"{s['safe_bad']}/{s['safe_n']}"])
    print(fmt_table(rrows, ["run", "risky sheets (trim/narrow waist beside non-narrow hips, or narrow shoulders)",
                            "other sheets"]))
    crows = []
    for cls in ("lean", "avg", "heavy"):
        for nm in names:
            v = [r for r in results[nm] if r["valid"] and _class_of(r["sheet"]) == cls]
            b = sum(1 for r in v if any(f["scored"] for f in r["fixes"]))
            crows.append([cls, nm, f"{b}/{len(v)}"])
    by = collections.defaultdict(dict)
    for cls, nm, val in crows:
        by[cls][nm] = val
    print(fmt_table([[cls] + [by[cls].get(nm, "") for nm in names] for cls in ("lean", "avg", "heavy")],
                    ["build class (lean = slight/lean/gaunt, heavy = stocky/stout/broad/stout-fat)"] + names))

    print("\n=== PER SOUL: wrong-part fix runs by run ===")
    prow = []
    for s in souls:
        row = [s["cid"], s["sex"][0], s["age"], sheet_brief(s["sheet"]),
               "R" if is_risky(s["sheet"]) else ""]
        for nm in names:
            r = next((x for x in results[nm] if x["cid"] == s["cid"]), None)
            row.append("-" if r is None or not r["valid"]
                       else sum(1 for f in r["fixes"] if f["scored"]))
        prow.append(row)
    print(fmt_table(prow, ["cid", "s", "age", "sheet", "risk"] + names))

    print("\n=== OFFENDING SENTENCES (raw model output; up to 6 per run) ===")
    for nm in names:
        shown = 0
        print(f"\n[{nm}]")
        for r in results[nm]:
            fx = [f for f in r["fixes"] if f["scored"]]
            if not fx or shown >= 6:
                continue
            shown += 1
            print(f"  {r['cid']} {r['sex'][0]}/{r['age']}  sheet: {sheet_brief(r['sheet'])}")
            for sent in (r["bad_sentences"] or ["(sentence not isolated)"])[:2]:
                print(f"    \"{sent.strip()}\"")
            for f in fx:
                why = (f"the sheet's {'/'.join(f['moved_from'])} word" if f["moved_from"]
                       else "not another part's sheet word")
                print(f"    fix: {f['field']} {f['was']!r} -> {f['now']!r}  ({why})")
        if not shown:
            print("  (none)")


def main():
    ap = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    ap.add_argument("--souls", type=int, default=40, help="sample size, even (default 40)")
    ap.add_argument("--pool", type=int, default=None, help="candidates rolled (default max(200, 5*souls))")
    ap.add_argument("--variants", default=",".join(DEFAULT_RUNS))
    ap.add_argument("--workers", type=int, default=2, help="calls in flight (server slots)")
    ap.add_argument("--limit", type=int, default=None, help="only the first K souls (smoke test)")
    ap.add_argument("--out-dir", default=os.environ.get("PROSEBENCH_OUT_DIR") or os.getcwd())
    ap.add_argument("--dry", action="store_true", help="no LLM: print variant diffs and the sample")
    ap.add_argument("--tag", default="")
    args = ap.parse_args()
    if args.souls % 2:
        ap.error("--souls must be even")

    runs = [v.strip() for v in args.variants.split(",") if v.strip()]
    for r in runs:
        if run_key(r) not in ("V0", "V1", "V2", "V3"):
            ap.error(f"unknown variant {r!r}")

    base_rules = pe.ADULT_FIELD_RULES
    for r in runs:                       # fail loudly on a drifted prompt, before any call
        variant_rules(run_key(r), base_rules)

    souls = build_souls(args.souls, args.pool)
    if args.limit:
        souls = souls[:args.limit]
    souls_index.clear()
    souls_index.update({s["cid"]: i for i, s in enumerate(souls)})
    digest = hashlib.sha1("|".join(
        f"{s['cid']}:{phys.describe_physique(s['sheet'], s['sex'], s['age'], s['cid'], [], bust_and_seat=False)}"
        for s in souls).encode()).hexdigest()[:12]

    print(f"=== SAMPLE: {len(souls)} souls (digest {digest}) ===")
    print(fmt_table([[s["cid"], s["sex"][0], s["age"], sheet_brief(s["sheet"]),
                      "R" if is_risky(s["sheet"]) else ""] for s in souls],
                    ["cid", "s", "age", "sheet", "risk"]))
    cov = {f: collections.Counter(s["sheet"].get(f) for s in souls)
           for f in ("body_shape", "waist", "hips", "shoulders")}
    for f, c in cov.items():
        print(f"  {f}: " + ", ".join(f"{k}={v}" for k, v in sorted(c.items(), key=lambda kv: str(kv[0]))))
    print(f"  risky sheets: {sum(1 for s in souls if is_risky(s['sheet']))} of {len(souls)}; "
          f"lean-class {sum(1 for s in souls if _class_of(s['sheet']) == 'lean')}, "
          f"heavy-class {sum(1 for s in souls if _class_of(s['sheet']) == 'heavy')}")

    sys_base = None
    if args.dry:
        first = souls[0]
        base_req = _messages_for(first, base_rules, None)
        sys_base = base_req["messages"][0]["content"]
        usr_base = base_req["messages"][1]["content"]
        print(f"\nparams sent by the production call: "
              f"{ {k: v for k, v in base_req.items() if k != 'messages'} }")
        print(f"baseline system prompt {len(sys_base)} chars, user prompt {len(usr_base)} chars")
        for s in souls:   # the pairs line must carry every word of the flowing line
            pairs_line(s["sheet"], s["sex"], s["age"], s["cid"], [])
        print(f"pairs_line covers the flowing line for all {len(souls)} souls (asserted)")
        for r in runs:
            key = run_key(r)
            req = _messages_for(first, variant_rules(key, base_rules), physique_fn_for(key))
            s2, u2 = req["messages"][0]["content"], req["messages"][1]["content"]
            print(f"\n--- {r}: system {len(s2)} chars, user {len(u2)} chars ---")
            if u2 != usr_base:
                # the only user-prompt difference allowed is the physique line's shape
                rx = re.compile(r'"physique": "(.*?)",\n')
                ma, mb = rx.search(usr_base), rx.search(u2)
                same_rest = (ma and mb and rx.sub("", usr_base, 1) == rx.sub("", u2, 1))
                print(f"  user prompt differs ONLY in the physique value: {bool(same_rest)}")
                if ma and mb:
                    print(f"    baseline: {ma.group(1)}\n    {r}: {mb.group(1)}")
            for tag, a, b in (("system", sys_base, s2),):
                ops = [o for o in difflib.SequenceMatcher(None, a, b, autojunk=False).get_opcodes()
                       if o[0] != "equal"]
                print(f"  {tag} diff vs baseline: {len(ops)} changed chunk(s)")
                for op, i1, i2, j1, j2 in ops:
                    print(f"    [{op}] ...{a[max(0, i1 - 50):i1]}"
                          f"<<{a[i1:i2]}>> became <<{b[j1:j2]}>>{a[i2:i2 + 50]}...")
        return

    if not wait_llama():
        print("llama-server on :8080 did not report ok; not starting it, giving up.")
        sys.exit(2)
    props = server_props()
    print(f"\nserver: {props}")
    from openai import OpenAI
    client = OpenAI(base_url=LLAMA + "/v1", api_key="not-needed")

    os.makedirs(args.out_dir, exist_ok=True)
    stamp = datetime.datetime.now().strftime("%Y%m%d-%H%M%S")
    path = os.path.join(args.out_dir, f"prosebench_{stamp}{('_' + args.tag) if args.tag else ''}.jsonl")
    lock = threading.Lock()
    fh = open(path, "w", encoding="utf-8")

    def sink(obj):
        with lock:
            fh.write(json.dumps(obj, ensure_ascii=False, default=str) + "\n")
            fh.flush()

    sink({"type": "header", "when": stamp, "argv": sys.argv, "souls": len(souls),
          "digest": digest, "server": props, "runs": runs,
          "rules_sha1": hashlib.sha1(base_rules.encode()).hexdigest(),
          "soul_ids": [s["cid"] for s in souls]})
    print(f"raw outputs -> {path}\n")

    results, walls = {}, {}
    t_all = time.time()
    for r in runs:
        print(f"--- {r} ---", flush=True)
        recs, wall = run_variant(r, souls, base_rules, client, args.workers, sink)
        results[r], walls[r] = recs, wall
        s = summarise(recs, wall)
        print(f"  {r}: {s['souls_bad']}/{s['valid']} souls with a wrong-part word, "
              f"{s['fix_runs']} fix runs, {s['invalid']} invalid, {wall:.0f}s\n", flush=True)
    print(f"total wall {time.time() - t_all:.0f}s")
    report(results, walls, souls)
    fh.close()
    print(f"\nraw outputs: {path}")


if __name__ == "__main__":
    main()
