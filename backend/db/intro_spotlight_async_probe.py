"""Probe: the spotlight endpoints never block, and the writer works in SLIDE ORDER.

The batch endpoint used to return only when every body was written (13 on the
8 GB playtest), so the first slide waited for the last. Now a background writer
works through the slides in order and the endpoints just report:

    GET /api/player/intro/spotlights      -> {bodies, pending, failed}
    GET /api/player/intro/spotlight/{cid} -> {body, pending, failed}

Pure and offline - the prose model is a fake that can be held shut:
    backend\\.venv\\Scripts\\python.exe backend\\db\\intro_spotlight_async_probe.py
"""
import os
import sys
import threading
import time

sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), ".."))
os.environ["SOVEREIGN_NO_LLM"] = "1"

import player_api as pa  # noqa: E402

PASSED, FAILED = [], []


def check(name, cond, detail=""):
    (PASSED if cond else FAILED).append(name)
    print(("PASS " if cond else "FAIL ") + name + (f" - {detail}" if detail else ""))



# THE SHIPPED WRITER PENS THE LORD'S OWN PAGE ALONE (user, 2026-10-19). This
# probe tests the writer's machinery (order, caching, failure), which is the
# same for every aspect, so it widens the set; the shipped default is pinned here.
check("the shipped writer pens only the lord's own page",
      pa._SPOTLIGHT_ASPECTS == ("self",), repr(pa._SPOTLIGHT_ASPECTS))
check("a soul's page is not wanted by the shipped writer",
      [w[0] for w in pa._spotlight_wanted({"slides": [
          {"key": "you", "char_id": "pid1", "self": True},
          {"key": "spotlight:a", "char_id": "a", "kin": True}]})] == ["pid1|self"])
pa._SPOTLIGHT_ASPECTS = ("self", "kin", "council", "bond")

SLIDES = [
    {"key": "realm", "heading": "The Realm"},
    {"key": "you", "char_id": "pid1", "self": True, "kin": True},
    {"key": "spotlight:a", "char_id": "a", "kin": True},
    {"key": "spotlight:b", "char_id": "b", "kin": True},
    {"key": "spotlight:c", "char_id": "c", "kin": False, "group": "bond"},
    {"key": "spotlight:d", "char_id": "d", "kin": False},
]
ORDER = ["pid1|self", "a|kin", "b|kin", "c|bond", "d|council"]

STORE = {"slides": SLIDES}
pa._load_intro = lambda: STORE
pa._save_intro = lambda payload: STORE.update(payload)
pa._player = lambda: ("pid1",)
pa._llm_slots = lambda default=2: 1          # ONE worker: completion order == submission order
pa._spotlight_llm_facts = lambda cid, pid, aspect="kin": f"FACTS {cid} {aspect}"
pa._spotlight_self_facts = lambda pid: "FACTS self"

started = []          # facts text, in the order prose began
gate = threading.Event()
hold_from = 2         # the third prose call and later wait on the gate


def fake_prose(facts, aspect="kin"):
    started.append(facts)
    if len(started) > hold_from:
        gate.wait(10)
    return f"prose<{facts}>"


pa._generate_spotlight_body = fake_prose

# --- the batch endpoint returns AT ONCE while prose is still being written ---
t0 = time.time()
r1 = pa.player_intro_spotlights_batch()
took = time.time() - t0
check("the batch returns without waiting for the writer", took < 2.0, f"{took:.2f}s")
check("the answer has the three keys", set(r1) == {"bodies", "pending", "failed"}, repr(sorted(r1)))

# wait until the first two are done and the third is in the model's hands
deadline = time.time() + 5
while len(started) < 3 and time.time() < deadline:
    time.sleep(0.02)
time.sleep(0.1)
r2 = pa.player_intro_spotlights_batch()
check("a finished slide is served while later ones are pending",
      set(r2["bodies"]) == set(ORDER[:2]), repr(sorted(r2["bodies"])))
check("the rest are pending, in slide order", r2["pending"] == ORDER[2:], repr(r2["pending"]))
check("nothing has failed", r2["failed"] == [])
check("prose began in SLIDE ORDER", started[:3] == [
    "FACTS self", "FACTS a kin", "FACTS b kin"], repr(started))

# --- the single endpoint: cached body, pending, and unknown, never blocking ---
s_ready = pa.player_intro_spotlight("a", "kin")
check("single: a written slide returns its body",
      s_ready == {"body": "prose<FACTS a kin>", "pending": False, "failed": False}, repr(s_ready))
s_wait = pa.player_intro_spotlight("c", "bond")
check("single: an unwritten slide is pending without blocking",
      s_wait["body"] == "" and s_wait["pending"] is True and s_wait["failed"] is False, repr(s_wait))
s_none = pa.player_intro_spotlight("zzz", "kin")
check("single: a key on no slide is neither pending nor failed",
      s_none == {"body": "", "pending": False, "failed": False}, repr(s_none))

# --- idempotent: asking again starts no second writer ------------------------
before = threading.active_count()
for _ in range(5):
    pa.player_intro_spotlights_batch()
check("starting the writer twice starts no second writer",
      threading.active_count() <= before, f"{before} -> {threading.active_count()}")

# --- release the model: everything lands, in order, and is frozen -----------
gate.set()
pa.spotlight_writer_join(10)
r3 = pa.player_intro_spotlights_batch()
check("all five are written", set(r3["bodies"]) == set(ORDER), repr(sorted(r3["bodies"])))
check("none pending, none failed", r3["pending"] == [] and r3["failed"] == [])
check("prose was submitted in slide order throughout",
      started == ["FACTS self", "FACTS a kin", "FACTS b kin", "FACTS c bond",
                  "FACTS d council"],
      repr(started))
check("what was written is frozen into the chronicle",
      set(STORE.get("spotlight_bodies") or {}) == set(ORDER))

# --- a failure leaves the slide empty, retried once, then FAILED -------------
pa._spotlight_cache.clear()
STORE["spotlight_bodies"] = {}
pa._spot_attempts.clear()
pa._generate_spotlight_body = lambda facts, aspect="kin": None
pa.player_intro_spotlights_batch()
pa.spotlight_writer_join(10)
r4 = pa.player_intro_spotlights_batch()         # restarts the single retry
check("one failure is not final: the slide reads pending while a retry runs",
      r4["failed"] == [] and set(r4["pending"]) == set(ORDER), repr(r4))
pa.spotlight_writer_join(10)
r5 = pa.player_intro_spotlights_batch()
check("after the retry it is FAILED, with no body", set(r5["failed"]) == set(ORDER)
      and not r5["bodies"] and not r5["pending"], repr(r5))
check("an empty body is never cached or frozen",
      not pa._spotlight_cache and not STORE.get("spotlight_bodies"))
pa._generate_spotlight_body = fake_prose
r6 = pa.player_intro_spotlights_batch()
check("a failed slide stops being retried (no endless hammering)",
      set(r6["failed"]) == set(ORDER))

print(f"\n{len(PASSED)} passed, {len(FAILED)} failed")
sys.exit(1 if FAILED else 0)
