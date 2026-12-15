"""Probe: the hand-written faith page agrees with the catalog it describes.

db/faith_slide.py replaced a model call with prose. Prose does not raise when it
goes stale — change a faith's marriage rule or rename a feast in
religion_catalog and the slide will keep confidently telling the player the old
thing forever. These checks are the tripwire: every faith must HAVE a page, and
every page must still say what its catalog entry says on the things that can be
checked mechanically.

Also pins the two wiring traps: the faith slide must never take the model's
answer, and the "did the chronicle generate?" gate must not wait on a slide the
model is never asked for (gating on it would freeze no chronicle, ever).

Pure and offline — no world, no model, no server:
    backend\\.venv\\Scripts\\python.exe backend\\db\\faith_slide_probe.py
"""
import os
import sys

sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), ".."))
os.environ["SOVEREIGN_NO_LLM"] = "1"

from db import faith_slide  # noqa: E402
from db import religion_catalog as rc  # noqa: E402

PASSED, FAILED = [], []


def check(name, cond, detail=""):
    (PASSED if cond else FAILED).append(name)
    print(("PASS " if cond else "FAIL ") + name + (f" — {detail}" if detail else ""))


# --- every faith has a page, and it is a PAGE ------------------------------
for rid, e in rc.CATALOG.items():
    body = faith_slide.body_for(rid)
    check(f"{e['name']}: has a bespoke page", bool(body))
    if not body:
        continue
    check(f"{e['name']}: the page is fleshed out", len(body) > 900,
          f"{len(body)} chars")
    check(f"{e['name']}: it is paragraphed", body.count("\n\n") >= 3,
          f"{body.count(chr(10) + chr(10))} breaks")

# --- the page still agrees with the catalog --------------------------------
for rid, e in rc.CATALOG.items():
    body = (faith_slide.body_for(rid) or "").lower()
    if not body:
        continue
    name = e["name"]
    d = e.get("doctrine") or {}

    missing = [fs["name"] for fs in (e.get("holy_days") or {}).get("festivals", [])
               if fs["name"].lower() not in body]
    check(f"{name}: names every feast the catalog keeps", not missing,
          f"missing {missing}")

    parish = ((e.get("clergy") or {}).get("parish") or "").lower()
    check(f"{name}: names its parish clergy ({parish})",
          not parish or parish in body)

    # Marriage: the page must not promise a household the rules forbid, nor
    # withhold one they allow. Three real cases, not two — Norse is monogamy
    # WITH concubines (one wife, and the frilla beside her).
    mono = d.get("marriage_type") == "monogamy"
    cap = d.get("concubine_cap") or 0
    says_one = any(w in body for w in ("one wife", "one husband", "one spouse"))
    says_plural = any(w in body for w in (
        "several wives", "four wives", "wives without number", "up to four"))
    says_concubines = "concubine" in body
    if mono:
        check(f"{name}: one spouse — the page says so", says_one)
        check(f"{name}: one spouse — the page offers no plural wives",
              not says_plural)
        if cap:
            check(f"{name}: concubines are offered (cap {cap})", says_concubines)
        else:
            # A page may NAME concubines to forbid them ("and no concubines");
            # what it may not do is OFFER them.
            offers = any(w in body for w in ("concubines besides", "and concubines"))
            check(f"{name}: concubines are not offered (cap 0)", not offers)
    else:
        check(f"{name}: plural marriage — the page says so", says_plural,
              f"marriage_type={d.get('marriage_type')} cap={cap}")
        check(f"{name}: concubines mentioned (cap {cap})",
              says_concubines or not cap)

    # Human sacrifice is the sharpest claim on any of these pages.
    hs = bool(d.get("human_sacrifice"))
    says_hs = ("they take a man" in body or "the share is a life" in body)
    check(f"{name}: human sacrifice claimed only where dealt ({hs})", says_hs == hs)

    # A faith whose women MUST rule cannot have a page about sons inheriting.
    if d.get("female_rulers") == "required":
        check(f"{name}: daughters inherit, and the page leads with it",
              "eldest daughter" in body)
        check(f"{name}: no sons-first line", "eldest son inherits" not in body)

    if d.get("child_faith") == "mother":
        check(f"{name}: the page says the faith passes through the mother",
              "mother" in body)

# --- the wiring ------------------------------------------------------------
import player_api as pa  # noqa: E402

check("faith is on the slide list", "faith" in dict(pa._INTRO_SLIDES))
check("faith is NOT asked of the model", "faith" not in dict(pa._LLM_SLIDES))
check("every other slide still is",
      {k for k, _ in pa._LLM_SLIDES} == {k for k, _ in pa._INTRO_SLIDES} - {"faith"})
check("the prompt never lists faith as a slide to write",
      "- faith:" not in pa._intro_prompt.__code__.co_consts.__str__())

FACTS = {
    "year": 1066,
    "player": {"id": "p1", "name": "Leif", "age": 24, "faith": "Slavic Paganism",
               "secret": "", "goals": [], "traits": [], "affair_is_sin": False},
    "faith": {"id": "rel_slavic", "name": "Slavic Paganism", "symbol": "x"},
    "realm": {"county": "Grimstead", "duchy": None, "kingdom": None,
              "liege": {}, "neighbours": []},
    "house": [], "council": [], "court": [], "land": {},
    "notable_lovers": [], "sitting": None,
    "home": None, "world_name": "W", "spotlights": [],
}
canned = pa._intro_template_body("faith", FACTS)
check("the faith slide renders the bespoke page",
      canned == faith_slide.BODIES["rel_slavic"])

# The model's answer for a canned slide must be DISCARDED, not preferred.
# _build_intro_slides skips the model entirely under SOVEREIGN_NO_LLM, so lift
# it here — _generate_intro is stubbed, nothing reaches a real server.
os.environ.pop("SOVEREIGN_NO_LLM", None)
pa._generate_intro = lambda f: {k: f"MODEL {k}" for k, _ in pa._INTRO_SLIDES}
pa._ai_client = object()
slides, generated = pa._build_intro_slides(FACTS)
faith_slides = [s for s in slides if s["key"] == "faith"]
check("the faith slide is served once", len(faith_slides) == 1)
check("...and it is NOT the model's",
      faith_slides[0]["body"] == faith_slide.BODIES["rel_slavic"],
      faith_slides[0]["body"][:60])
check("...while the other slides still are",
      next(s for s in slides if s["key"] == "you")["body"] == "MODEL you")
check("a full model reply still counts as generated", generated)

# The gate must not wait on the slide the model is never asked for.
pa._generate_intro = lambda f: {k: f"MODEL {k}" for k, _ in pa._LLM_SLIDES}
_slides, generated2 = pa._build_intro_slides(FACTS)
check("a reply with every ASKED slide counts as generated", generated2)
pa._generate_intro = lambda f: {k: f"MODEL {k}" for k, _ in pa._LLM_SLIDES
                                if k != "you"}
_slides, generated3 = pa._build_intro_slides(FACTS)
check("a reply missing a real slide still counts as a failure", not generated3)

print(f"\n{len(PASSED)} passed, {len(FAILED)} failed")
sys.exit(1 if FAILED else 0)
