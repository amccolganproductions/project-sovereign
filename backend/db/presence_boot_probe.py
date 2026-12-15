"""Regression probe: /api/player/presence as the FIRST call after boot.

The live-position dict is seeded lazily (fetch_characters), but a freshly
loaded world's client asks presence first — before any roster fetch. The
un-healed dict reported the player nowhere -> present=false -> the stale
"(You are not in X — use Travel here)" banner on the player's OWN keep.
player_node() now self-heals via ensure_player_placed().

Run: powershell -File run_probe.ps1 presence_boot_probe.py -World <id>
"""
import os
import sys

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))

if not os.environ.get("SOVEREIGN_WORLD_DIR"):
    print("REFUSING to run: SOVEREIGN_WORLD_DIR unset — use run_probe.ps1.")
    sys.exit(2)
os.environ.setdefault("SOVEREIGN_NO_LLM", "1")

PASS = 0
FAIL = 0


def check(label, ok):
    global PASS, FAIL
    if ok:
        PASS += 1
        print(f"PASS {label}")
    else:
        FAIL += 1
        print(f"FAIL {label}")


def main():
    # Import boots the world copy — deliberately touch NOTHING that would
    # run fetch_characters before the presence call.
    import main as m  # noqa: F401
    import move_engine
    import player_api

    locs = m.character_locations
    pid = move_engine.player_id()
    check("substrate: the dict has NO player entry at boot (the bug's precondition)",
          locs.get(pid) is None)

    # THE user repro: presence asked first. Must heal, not shrug.
    node = move_engine.player_node()
    check("player_node() self-heals from the LOCATED_IN edge", node is not None)
    check("the heal wrote the dict", locs.get(pid) == node)

    info = player_api.player_presence(node=node)
    check("presence for the player's own node is TRUE on first ask",
          info["present"] is True)
    check("presence reports the healed player_node",
          info["player_node"] == node)

    # And an ancestor (the keep/fort the scene is keyed by) is present too.
    chain = move_engine.ancestry(node)
    anc = chain[1] if len(chain) > 1 else node
    info2 = player_api.player_presence(node=anc)
    check("presence for the containing node is TRUE", info2["present"] is True)

    print(f"\n{PASS} passed, {FAIL} failed")
    sys.exit(1 if FAIL else 0)


if __name__ == "__main__":
    main()
