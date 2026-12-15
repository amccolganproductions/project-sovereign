"""
Noble-attendant probe — a noble and the servant who dresses them are no
strangers, in EVERY keep, from the day the household exists.

The law ("one page or handmaid per noble chamber, and they know each other")
was real but ran in one place only: a boot pass over the PLAYER's own fort.
Measured on a live save, 396 of the realm's 417 nobles had no bound
attendant at all — so the handmaid who attended a visiting lady every
morning of her life met her as a stranger, and the lady, asked, could not
say who the girl was.

It belongs to the household pass instead: every fort staffs itself once (at
world birth for the player's and his liege's seats,
`ensure_startup_households`; on first approach for everywhere else), and the
attendants are part of that staffing.

Pins: `bond_attendant` lays both edges recognition is made of and is
idempotent; `ensure_noble_attendants` covers every noble of a fort and heals
a binding made before the seeding existed; `ensure_castle_household` runs
the law for a fort that is not the player's.

Runs on a COPY of the world (never the live file):
    powershell -ExecutionPolicy Bypass -File backend\\db\\run_probe.ps1 noble_attendant_probe.py
"""
import os
import sys

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))

if not os.environ.get("SOVEREIGN_WORLD_DIR"):
    print("REFUSING to run: SOVEREIGN_WORLD_DIR unset — use run_probe.ps1 "
          "(the live world must never be opened by a probe).")
    sys.exit(2)
os.environ.setdefault("SOVEREIGN_NO_LLM", "1")

import main  # noqa: E402  — boots the world copy exactly as uvicorn would
from db import household_generator as hg  # noqa: E402

PASSED, FAILED = [], []


def check(name, cond):
    (PASSED if cond else FAILED).append(name)
    print(("PASS " if cond else "FAIL ") + name)


def rows(q, p=None):
    res = main.conn.execute(q, p or {})
    out = []
    while res.has_next():
        out.append(res.get_next())
    return out


def knows(a, b):
    return bool(rows("MATCH (a:Character {id:$a})-[:KNOWS_NAME]->"
                     "(b:Character {id:$b}) RETURN 1 LIMIT 1",
                     {"a": a, "b": b}))


def met(a, b):
    return bool(rows("MATCH (a:Character {id:$a})-[:HAS_MET]-"
                     "(b:Character {id:$b}) RETURN 1 LIMIT 1",
                     {"a": a, "b": b}))


def recognised(noble, page):
    return met(noble, page) and knows(noble, page) and knows(page, noble)


# ---------------------------------------------------------------------------
# 1. The bond itself.
# ---------------------------------------------------------------------------
pid = rows("MATCH (c:Character) WHERE 'Player' IN c.roles RETURN c.id")[0][0]
pg = hg.page_of(main.conn, pid)
check("the player's own attendant exists", bool(pg))
check("and knows their lord, both ways", bool(pg) and recognised(pid, pg))

check("bond_attendant refuses a soul bonded to themselves",
      hg.bond_attendant(main.conn, pid, pid) is False)
check("bond_attendant refuses a missing half",
      hg.bond_attendant(main.conn, pid, None) is False)
check("bond_attendant is idempotent",
      hg.bond_attendant(main.conn, pid, pg) is True and recognised(pid, pg))

# A binding made before the seeding existed: strip the edges and heal.
for _a, _b in ((pid, pg), (pg, pid)):
    # Directed both ways — Kuzu will not DELETE off an undirected match.
    main.conn.execute(
        "MATCH (a:Character {id:$a})-[r:HAS_MET]->(b:Character {id:$b}) "
        "DELETE r", {"a": _a, "b": _b})
    main.conn.execute(
        "MATCH (a:Character {id:$a})-[r:KNOWS_NAME]->(b:Character {id:$b}) "
        "DELETE r", {"a": _a, "b": _b})
check("(fixture) the old, unrecognised binding", not recognised(pid, pg))
hg.ensure_noble_attendants(main.conn, hg._fort_around(main.conn, pid))
check("a binding made before the seeding HEALS", recognised(pid, pg))

# ---------------------------------------------------------------------------
# 2. A keep that is not the player's — the one that was never covered.
# ---------------------------------------------------------------------------
home = hg._fort_around(main.conn, pid)
forts = rows("MATCH (f:LocationNode) WHERE f.type = 'Fortification' "
             "RETURN f.id, f.name")
target = None
for fid, fname in forts:
    if fid == home:
        continue
    nobles = hg._fort_nobles(main.conn, fid)
    unserved = [n for n in nobles if not hg.page_of(main.conn, n)]
    if len(unserved) >= 2:
        target = (fid, fname, nobles, unserved)
        break
check("the realm holds a keep whose nobles are unattended", target is not None)

if target:
    fid, fname, nobles, unserved = target
    print(f"\n  {fname}: {len(nobles)} nobles, {len(unserved)} of them "
          f"with no attendant at all")
    before = len(rows("MATCH (c:Character) WHERE coalesce(c.serves_cid,'') "
                      "<> '' RETURN c.id"))

    hg.ensure_castle_household(main.conn, fid)

    served, known, mismatched = [], [], []
    for n in hg._fort_nobles(main.conn, fid):
        p = hg.page_of(main.conn, n)
        if not p:
            continue
        served.append(n)
        if recognised(n, p):
            known.append(n)
        g = rows("MATCH (c:Character {id:$i}) RETURN c.gender", {"i": n})
        r = rows("MATCH (c:Character {id:$i}) RETURN c.roles", {"i": p})
        want = "Handmaid" if (g and g[0][0] == "Female") else "Page"
        if r and want not in (r[0][0] or []):
            mismatched.append((n, want, r[0][0]))
    print(f"  after staffing: {len(served)}/{len(hg._fort_nobles(main.conn, fid))} "
          f"nobles served, {len(known)} of those recognised")
    check("staffing the keep gives EVERY noble an attendant",
          len(served) == len(hg._fort_nobles(main.conn, fid)))
    check("and every one of those pairs knows each other",
          len(known) == len(served) and served)
    check("a lady is given a handmaid, a lord a page", not mismatched)

    after = len(rows("MATCH (c:Character) WHERE coalesce(c.serves_cid,'') "
                     "<> '' RETURN c.id"))
    check("the mint actually bound new attendants", after > before)

    # Idempotent: a second pass hires nobody.
    again = hg.ensure_noble_attendants(main.conn, fid)
    check("a second pass over the same keep hires nobody", again == 0)
    check("and nobody lost their attendant",
          len(rows("MATCH (c:Character) WHERE coalesce(c.serves_cid,'') <> '' "
                   "RETURN c.id")) == after)

# ---------------------------------------------------------------------------
# 3. The bond must be SAID, not merely stored.
# ---------------------------------------------------------------------------
# Graph edges alone were not enough: with his page's name sitting among a
# dozen others in SECTION 2 and nothing to say what the man WAS to him, a
# duke called his own page "just a girl of the house… I do not keep a ledger
# of every face that carries a tray". A name is not a relationship.
import move_engine  # noqa: E402


class _FakeMsg:
    def __init__(self, c):
        self.content = c
        self.reasoning_content = ""


class _FakeChoice:
    def __init__(self, c):
        self.message = _FakeMsg(c)


class _FakeResp:
    def __init__(self, c):
        self.choices = [_FakeChoice(c)]


CANNED = ('{"thought": "…", "action": "*He nods.*", "speech": "Aye.", '
          '"stated_facts": [], "change_clothing": null, "whisper": false, '
          '"transition_to_passive": false, "leave_room": false, '
          '"approve_join": null, "move_to": "none"}')


class _FakeCompletions:
    def __init__(self, log):
        self.log = log

    def create(self, **kw):
        self.log.append(kw)
        return _FakeResp(CANNED)


class _FakeClient:
    def __init__(self):
        self.calls = []
        self.chat = type("C", (), {})()
        self.chat.completions = _FakeCompletions(self.calls)


def prompt_for(speaker_id, cast):
    fake = _FakeClient()
    speaker = next(c for c in cast if c["id"] == speaker_id)
    main.run_dialogue_generation(fake, speaker, [], main.conn, cast)
    msgs = fake.calls[-1]["messages"]
    return "\n".join(m["content"] for m in msgs)


# Interiors are LAZY — stand the player in a real room of his own keep, or
# there is no scene for anyone to be present in.
keeps = rows("MATCH (f:LocationNode {id: $f})-[:CONTAINS]->(s:LocationNode) "
             "WHERE s.type = 'Structure' RETURN s.id, s.name", {"f": home})
keep_id = next((k[0] for k in keeps if "Keep" in (k[1] or "")),
               keeps[0][0] if keeps else None)
if keep_id:
    main.travel_to_room(main.TravelRequest(room_id=keep_id))
room = main.character_locations.get(pid)
check("the player stands in a room of his keep", bool(room))

# A noble who is NOT the player (the player's own prompt is never built) and
# their attendant, both standing in the room.
lord = next((n for n in sorted(hg._fort_nobles(main.conn, home))
             if n != pid and hg.page_of(main.conn, n)), None)
check("the player's keep holds another attended noble", lord is not None)
if lord:
    boy = hg.page_of(main.conn, lord)
    main.conn.execute("MATCH (c:Character {id:$i}) SET c.is_placeholder = false",
                      {"i": boy})
    main.conn.execute("MATCH (c:Character {id:$i}) SET c.is_placeholder = false",
                      {"i": lord})
    for cid in (lord, boy):
        move_engine._write_both(cid, room)
    _pl, _npcs = main.fetch_characters(main.conn)
    cast = [_pl] + _npcs
    lord_name = next((c["name"] for c in cast if c["id"] == lord), "?")
    boy_name = next((c["name"] for c in cast if c["id"] == boy), "?")
    print(f"\n  {lord_name} is attended by {boy_name}")

    check("both stand in the scene",
          any(c["id"] == lord for c in cast) and any(c["id"] == boy for c in cast))

    lord_prompt = prompt_for(lord, cast)
    # NOT a bare "YOUR OWN" — rule 10 of the static block is "YOUR OWN WILL",
    # and matching that would let this check pass with no service line at all.
    MARK = "bound to your service and no one else"
    seg = [ln for ln in lord_prompt.splitlines() if MARK in ln]
    print(f"  lord is told: {seg[0].strip()[:200] if seg else '(nothing)'}")
    check("the lord is told this is HIS OWN page/handmaid",
          MARK in lord_prompt and "attend you daily" in lord_prompt)
    check("and they are named in his prompt", boy_name in lord_prompt)

    boy_prompt = prompt_for(boy, cast)
    seg2 = [ln for ln in boy_prompt.splitlines()
            if "THEIR OWN bound servant" in ln]
    print(f"  servant is told: {seg2[0].strip()[:200] if seg2 else '(nothing)'}")
    check("the servant is told whom they serve",
          "THEIR OWN bound servant" in boy_prompt)
    check("and their master is named in their prompt", lord_name in boy_prompt)

print(f"\n{len(PASSED)} passed, {len(FAILED)} failed")
for f in FAILED:
    print("  FAILED: " + f)
sys.exit(1 if FAILED else 0)
