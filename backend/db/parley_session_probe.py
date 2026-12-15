"""
Two conversations at once — and the player's is not one of them.

parley_turn used to read the scene off main's module globals: ONE transcript, ONE
member set, ONE whisper flag. That silently asserted the world could hold only
one conversation, the player's. The moment two NPCs hold a private scene in the
solar, that assertion becomes a bug you can see: their words land in the player's
transcript, they join the player's parley, and their lowered voices narrow who
can overhear the LORD.

A conversation is an object now. This probe pins the two properties the whole
refactor rests on, and the gate that keeps the keep sane:

  1. The PLAYER's session is a VIEW over main's globals, not a copy — so the
     player's dialogue (the core loop of the game) is byte-for-byte the thing it
     always was, and main's ~240 references to those globals still work. It must
     survive main REBINDING them (`session_history = []` on end-scene), which a
     copy would not.
  2. An NPC session is ISOLATED. Nothing it does can reach the player's scene.
  3. Exactly ONE background conversation runs at a time, and it is held for the
     LIFE of the scene, not one turn — a conversation mid-sentence has not
     finished, and the souls in it are not free to be given something else to do.

Pure python, no world, no kuzu, no LLM:
    backend\\.venv\\Scripts\\python.exe backend\\db\\parley_session_probe.py
"""
import os
import sys
import types

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))

from parley_session import (  # noqa: E402
    NpcParley, PlayerParley, background_parley, busy_cids, claim_background,
    release_background,
)

PASSED, FAILED = [], []


def check(name, cond):
    (PASSED if cond else FAILED).append(name)
    print(("PASS " if cond else "FAIL ") + name)


def fake_main():
    """A stand-in for main, carrying the same singleton scene-state globals."""
    m = types.ModuleType("fake_main")
    m.session_history = []
    m.active_parley_members = set()
    m.pending_join_requests = set()
    m.turns_since_last_speech = {}
    m.witnessed_history = {}
    m.player_was_told = {}
    m.scene_participants = set()
    m.scene_bracket_deltas = {}
    m.bed_rolled_with = set()
    m.is_whispering = False
    m.player_whispering = False
    return m


m = fake_main()
p = PlayerParley(m, "player-1")

# 1. The player's session is a VIEW: every write reaches main's own globals.
p.history.append(("Owen", "Well met."))
p.members.add("npc-a")
p.turns_since["npc-a"] = 0
p.participants.add("npc-a")
p.bed_rolled_with.add("npc-a")
check("a write through the session reaches main's transcript",
      m.session_history == [("Owen", "Well met.")])
check("...and main's member set", m.active_parley_members == {"npc-a"})
check("...and main's silent-turn counter", m.turns_since_last_speech == {"npc-a": 0})
check("...and the Reckoning's roll of who spoke", m.scene_participants == {"npc-a"})
check("...and the once-per-scene bed roll", m.bed_rolled_with == {"npc-a"})

# A bool cannot be aliased — the setter must rebind main's global for real.
p.whispering = True
check("whispering rebinds main's global (a copy would strand it)",
      m.is_whispering is True)
p.whispering = False
check("...and back again", m.is_whispering is False)

# main REBINDS these on end-scene (`session_history = []`). The view must follow
# the new object; a snapshot taken at construction would keep writing to the old.
m.session_history = []
check("the view follows main's REBIND, not the dead list",
      p.history == [] and p.history is m.session_history)

# 2. THE WHOLE POINT: an NPC scene cannot touch the player's conversation.
m.session_history.append(("Owen", "Speak, then."))
npc = NpcParley(["npc-b", "npc-c"])
npc.history.append(("Aldith", "You have been avoiding the hall, my lord."))
npc.whispering = True
npc.bed_rolled_with.add("npc-c")
check("the NPC scene keeps its own transcript",
      npc.history == [("Aldith", "You have been avoiding the hall, my lord.")])
check("the player's transcript is UNTOUCHED by it",
      m.session_history == [("Owen", "Speak, then.")])
check("the player's members are untouched", m.active_parley_members == {"npc-a"})
check("their lowered voices do not narrow the LORD's earshot",
      m.is_whispering is False)
check("their bedding does not spend the player's roll",
      m.bed_rolled_with == {"npc-a"})
check("an NPC scene has no player standing in it",
      npc.player_id is None and not npc.has_player)
check("the player's does", p.has_player and p.player_id == "player-1")

# 3. One background conversation at a time, held for the LIFE of the scene.
release_background()
check("the first NPC scene claims the keep's slot", claim_background(npc) is True)
check("a second is refused while it runs",
      claim_background(NpcParley(["npc-d", "npc-e"])) is False)
check("the live scene is findable", background_parley() is npc)
check("BOTH souls inside it are busy", busy_cids() == {"npc-b", "npc-c"})
release_background(npc)
check("released, the keep is free again", claim_background(NpcParley(["npc-d"])) is True)
check("and nobody is busy once it ends", busy_cids() == {"npc-d"})
release_background()
check("with no scene at all, nobody is busy", busy_cids() == set())

print(f"\n{len(PASSED)} passed, {len(FAILED)} failed")
sys.exit(1 if FAILED else 0)
