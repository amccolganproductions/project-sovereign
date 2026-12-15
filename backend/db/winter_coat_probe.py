"""winter_coat_probe — winter coat wardrobe, auto-dress toggle, cold prompt note,
and KV-prefix stability.

Runs on a COPY of the world (never the live file):
    backend/.venv/Scripts/python.exe backend/db/run_probes.py --probe winter_coat_probe
"""
import datetime
import json
import os
import sys

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))

if not os.environ.get("SOVEREIGN_WORLD_DIR"):
    print("REFUSING to run: SOVEREIGN_WORLD_DIR unset — use run_probes.py.")
    sys.exit(2)
os.environ.setdefault("SOVEREIGN_NO_LLM", "1")

import inventory_api            # noqa: E402
import main                     # noqa: E402
import move_engine              # noqa: E402
import player_api               # noqa: E402
from db import dressing         # noqa: E402
from db import idle_engine as ie  # noqa: E402
from db import outfit_catalogue as OC  # noqa: E402
from db import outfit_store     # noqa: E402
from db import outfit_values as OV     # noqa: E402
from db import probe_harness as ph     # noqa: E402
from db import vampire_sun      # noqa: E402
from db import wardrobe         # noqa: E402
from db import weather          # noqa: E402
from db import winter_coat as wc       # noqa: E402

PASSED, FAILED = [], []


def check(name, cond, detail=""):
    (PASSED if cond else FAILED).append(name)
    print(("PASS " if cond else "FAIL ") + name
          + (f" — {detail}" if detail and not cond else ""), flush=True)


conn = main.conn
ph.assert_single_identity()

pid = ph.rows(conn, "MATCH (c:Character) WHERE 'Player' IN c.roles RETURN c.id ORDER BY c.id LIMIT 1")[0][0]
npc_rows = ph.rows(
    conn,
    "MATCH (c:Character)-[:SLEEPS_AT]->(r:LocationNode) "
    "WHERE coalesce(c.is_dead, false) = false "
    "AND coalesce(c.is_placeholder, false) = false "
    "AND NOT 'Player' IN c.roles "
    "RETURN c.id, r.id ORDER BY c.id LIMIT 3",
)
check("setup: found player and bedded NPC", bool(pid) and len(npc_rows) >= 1, str(npc_rows))
npc_id, npc_bed = npc_rows[0]

# Find one indoor room and one outdoor node in the same county.
all_locs = ph.rows(conn, "MATCH (l:LocationNode) RETURN l.id, l.type ORDER BY l.id")
indoor_id = next((lid for lid, lt in all_locs if lt == "Room" and not vampire_sun.open_sky(conn, lid)), None)
outdoor_id = next((lid for lid, lt in all_locs if lt in ("Settlement", "Fortification") and vampire_sun.open_sky(conn, lid)), None)
check("setup: indoor and outdoor nodes exist", bool(indoor_id) and bool(outdoor_id),
      f"in={indoor_id} out={outdoor_id}")


def _set_month(month):
    d = datetime.date(1066, month, 15)
    conn.execute("MATCH (g:GameState) SET g.current_date = $d, g.current_time = 720, g.weather_state = ''",
                 {"d": d})


def _item_blob(iid):
    r = ph.rows(conn, "MATCH (i:ItemNode {id: $i}) RETURN i.blob", {"i": iid})
    return json.loads(r[0][0]) if r and r[0][0] else None


def _strip_outer(cid):
    rec = outfit_store.load_outfit(conn, cid) or {}
    worn = {s: dict(i) for s, i in (rec.get("worn") or {}).items() if i}
    if "outer" in worn:
        worn.pop("outer", None)
        outfit_store.wear(conn, cid, worn, off_kept=outfit_store.CARRIED, auto_coat=None)


# ---------------------------------------------------------------------------
# WC1: Catalogue & 3D garment map parity
# ---------------------------------------------------------------------------
check("WC1a winter_coat in outfit_catalogue.CATALOGUE",
      "winter_coat" in OC.CATALOGUE and OC.CATALOGUE["winter_coat"]["slot"] == "outer")
check("WC1b winter_coat in UNWORN_DAILY (does not shift everyday indoor rolls)",
      "winter_coat" in OV.UNWORN_DAILY and "winter_coat" in OV.OCCASION)
repo_root = os.path.abspath(os.path.join(os.path.dirname(__file__), "..", ".."))
gm_path = os.path.join(repo_root, "spikes", "mannequin", "gamemap")
if gm_path not in sys.path:
    sys.path.insert(0, gm_path)
import garment_map as GM  # noqa: E402
cat_json = json.loads(open(os.path.join(gm_path, "catalogue_data.json"), encoding="utf-8").read())
check("WC1c winter_coat mapped in 3D garment_map and catalogue_data.json",
      "winter_coat" in GM.MAP and "winter_coat" in cat_json["garments"])

# ---------------------------------------------------------------------------
# WC2: Wardrobe minting (player carried, NPC in home chest) & lazy existing-save mint
# ---------------------------------------------------------------------------
outfit_store.ensure_dressed(conn, pid)
wardrobe.ensure(conn, pid)
p_home = outfit_store.wardrobe_home(conn, pid)
p_coat, _ = wc.ensure_winter_coat(conn, pid)
check("WC2a player owns a winter_coat garment", p_coat is not None and p_coat["inst"]["g"] == "winter_coat",
      str(p_coat))
p_blob = _item_blob(p_coat["item_id"]) if p_coat else {}
check("WC2b freshly minted player winter coat starts in wardrobe home (chest)",
      p_blob.get("kept") == p_home, str(p_blob))

outfit_store.ensure_dressed(conn, npc_id)
wardrobe.ensure(conn, npc_id)
n_coat, _ = wc.ensure_winter_coat(conn, npc_id)
check("WC2c bedded NPC owns a winter_coat with _spare_ id",
      n_coat is not None and "_spare_" in n_coat["item_id"], str(n_coat))

# Simulate a pre-existing minted save missing winter_coat -> ensure_winter_coat lazily adds it.
if len(npc_rows) >= 2:
    old_npc = npc_rows[1][0]
    outfit_store.ensure_dressed(conn, old_npc)
    wardrobe.ensure(conn, old_npc)
    for e in wc._owned_winter_coats(conn, old_npc):
        conn.execute("MATCH (c:Character {id: $c})-[r:OWNS_ITEM]->(i:ItemNode {id: $i}) DELETE r",
                     {"c": old_npc, "i": e["item_id"]})
        conn.execute("MATCH (i:ItemNode {id: $i}) DELETE i", {"i": e["item_id"]})
    check("WC2d pre-existing minted soul has no winter_coat before lazy ensure",
          not wc._owned_winter_coats(conn, old_npc))
    lazy_coat, minted_now = wc.ensure_winter_coat(conn, old_npc)
    check("WC2e ensure_winter_coat lazily mints winter_coat on older minted save",
          lazy_coat is not None and minted_now is True, str(lazy_coat))

# ---------------------------------------------------------------------------
# WC3: Cold weather indoor -> outdoor auto-dress ON & indoor auto-remove to carried
# ---------------------------------------------------------------------------
_set_month(1)  # January -> cold (<= 8C)
t_jan = wc.temp_at_node(conn, outdoor_id, now_min=720)
check("WC3 setup: January outdoor temperature is cold (<= COLD_TEMP_C)",
      t_jan is not None and t_jan <= wc.COLD_TEMP_C, f"temp={t_jan}")

wc.set_auto_dress(True)
_strip_outer(pid)
move_engine._write_both(pid, indoor_id)
mv_out = move_engine.move_player(
    outdoor_id, charge_minutes=False, run_schedule=False, run_parley=False,
    validate_reach=False, lock="none",
)
rec_out = outfit_store.load_outfit(conn, pid)
outer_out = (rec_out.get("worn") or {}).get("outer") or {}
check("WC3a player auto-equips winter_coat when stepping outside in cold",
      mv_out.get("coat_changed") is True
      and outer_out.get("g") == "winter_coat"
      and rec_out.get("auto_coat") == outer_out.get("item_id"),
      f"mv={mv_out.get('coat_changed')} outer={outer_out} auto={rec_out.get('auto_coat')}")

mv_in = move_engine.move_player(
    indoor_id, charge_minutes=False, run_schedule=False, run_parley=False,
    validate_reach=False, lock="none",
)
rec_in = outfit_store.load_outfit(conn, pid)
coat_blob_in = _item_blob(outer_out["item_id"])
check("WC3b player auto-removes winter_coat indoors into kept='carried' and clears auto_coat",
      mv_in.get("coat_changed") is True
      and not (rec_in.get("worn") or {}).get("outer")
      and not rec_in.get("auto_coat")
      and coat_blob_in.get("kept") == outfit_store.CARRIED
      and coat_blob_in.get("carrier") == pid,
      f"mv={mv_in.get('coat_changed')} worn_outer={(rec_in.get('worn') or {}).get('outer')} blob={coat_blob_in}")

# Manual dress puts on winter_coat -> auto_coat is None -> stepping indoors respects manual choice!
dr_on = dressing.dress(conn, pid, {"outer": outer_out["item_id"]}, room_id=indoor_id,
                       locations=main.character_locations)
check("WC3c manual dress equips carried winter_coat cleanly", dr_on.get("ok") is True, str(dr_on))
move_engine.move_player(outdoor_id, charge_minutes=False, run_schedule=False, run_parley=False,
                        validate_reach=False, lock="none")
mv_in_man = move_engine.move_player(indoor_id, charge_minutes=False, run_schedule=False, run_parley=False,
                                    validate_reach=False, lock="none")
rec_man = outfit_store.load_outfit(conn, pid)
check("WC3d stepping indoors does NOT remove a manually worn winter_coat",
      mv_in_man.get("coat_changed") is False
      and ((rec_man.get("worn") or {}).get("outer") or {}).get("item_id") == outer_out["item_id"])

# Manually taking off winter_coat keeps it carried on the player's person.
dr_off = dressing.dress(conn, pid, {"outer": None}, room_id=indoor_id,
                        locations=main.character_locations)
coat_blob_man = _item_blob(outer_out["item_id"])
check("WC3e manually taking off winter_coat keeps it carried on the player",
      dr_off.get("ok") is True and coat_blob_man.get("kept") == outfit_store.CARRIED
      and coat_blob_man.get("carrier") == pid, str(coat_blob_man))

# ---------------------------------------------------------------------------
# WC4: Auto-dress OFF opt-out via API (player skipped, NPC still dresses)
# ---------------------------------------------------------------------------
res_toggle = player_api.post_wardrobe_auto_coat(player_api.AutoCoatBody(enabled=False))
check("WC4a /api/wardrobe/auto_coat toggles auto-dress off",
      res_toggle == {"enabled": False} and wc.auto_dress_enabled() is False)

mv_off = move_engine.move_player(outdoor_id, charge_minutes=False, run_schedule=False, run_parley=False,
                                 validate_reach=False, lock="none")
rec_off = outfit_store.load_outfit(conn, pid)
check("WC4b with auto-dress OFF, player stays coat-free when stepping outside in cold",
      mv_off.get("coat_changed") is False and not (rec_off.get("worn") or {}).get("outer"))

# NPC still puts on winter_coat when stepping outside via _set_room, and removes indoors.
_strip_outer(npc_id)
main.character_locations[npc_id] = indoor_id
ie._set_room(conn, main.character_locations, npc_id, outdoor_id, arrival=False, player_id=pid, now_min=720)
n_rec_out = outfit_store.load_outfit(conn, npc_id)
check("WC4c NPC still puts on winter_coat stepping outside even when player opt-out is OFF",
      ((n_rec_out.get("worn") or {}).get("outer") or {}).get("g") == "winter_coat"
      and bool(n_rec_out.get("auto_coat")), str(n_rec_out.get("worn", {}).get("outer")))
ie._set_room(conn, main.character_locations, npc_id, indoor_id, arrival=False, player_id=pid, now_min=720)
n_rec_in = outfit_store.load_outfit(conn, npc_id)
check("WC4d NPC sheds auto winter_coat indoors into carried",
      not (n_rec_in.get("worn") or {}).get("outer") and not n_rec_in.get("auto_coat"))

player_api.post_wardrobe_auto_coat(player_api.AutoCoatBody(enabled=True))

# ---------------------------------------------------------------------------
# WC5: Warm weather (July) -> no auto winter coat
# ---------------------------------------------------------------------------
_set_month(7)
t_jul = wc.temp_at_node(conn, outdoor_id, now_min=720)
check("WC5 setup: July outdoor temperature is warm (> COLD_TEMP_C)",
      t_jul is not None and t_jul > wc.COLD_TEMP_C, f"temp={t_jul}")
move_engine._write_both(pid, indoor_id)
_strip_outer(pid)
mv_warm = move_engine.move_player(outdoor_id, charge_minutes=False, run_schedule=False, run_parley=False,
                                  validate_reach=False, lock="none")
check("WC5a stepping outside in July does NOT put on a winter_coat",
      mv_warm.get("coat_changed") is False
      and not ((outfit_store.load_outfit(conn, pid) or {}).get("worn") or {}).get("outer"))

# ---------------------------------------------------------------------------
# WC6: Naked guard — never auto-dress a stripped character
# ---------------------------------------------------------------------------
_set_month(1)
move_engine._write_both(pid, indoor_id)
dressing.undress(conn, pid, room_id=indoor_id, locations=main.character_locations)
mv_bare = move_engine.move_player(outdoor_id, charge_minutes=False, run_schedule=False, run_parley=False,
                                  validate_reach=False, lock="none")
check("WC6 stripped player stepping outside in cold is NOT auto-dressed",
      mv_bare.get("coat_changed") is False
      and not (outfit_store.load_outfit(conn, pid) or {}).get("worn"))
dressing.redress(conn, pid, room_id=indoor_id, locations=main.character_locations)

# ---------------------------------------------------------------------------
# WC7: Cold prompt note (volatile user_prompt only; system_prompt byte-identical; no penalties)
# ---------------------------------------------------------------------------
class _Msg:
    def __init__(self, c):
        self.content = c
        self.reasoning_content = ""


class _Resp:
    def __init__(self, c):
        self.choices = [type("Ch", (), {"message": _Msg(c)})()]
        self.usage = None


class _FakeClient:
    def __init__(self):
        self.calls = []
        outer = self

        class _Comp:
            def create(self, **kw):
                outer.calls.append(kw)
                return _Resp(json.dumps({
                    "thought": "t", "acts": [], "speech": "Aye, my lord.",
                    "beat": "", "feelings": [], "mood": None, "voice": "normal",
                    "leave_room": False, "order": None, "resolve": None,
                    "order_response": None, "note_to_self": None,
                    "stated_facts": {}, "change_clothing": None,
                }))

        self.chat = type("C", (), {})()
        self.chat.completions = _Comp()


def _prompts(speaker, chars):
    fk = _FakeClient()
    main.run_dialogue_generation(fk, speaker, [], conn, chars)
    msgs = fk.calls[-1]["messages"]
    return (next(m["content"] for m in msgs if m["role"] == "system"),
            next(m["content"] for m in msgs if m["role"] == "user"))


_set_month(1)
_strip_outer(pid)
_strip_outer(npc_id)
move_engine._write_both(pid, outdoor_id)
move_engine._write_both(npc_id, outdoor_id)
main.character_locations[pid] = outdoor_id
main.character_locations[npc_id] = outdoor_id
p_char, all_c = main.fetch_characters(conn)
by_id = {c["id"]: c for c in [p_char, *all_c] if c}
spk = by_id[npc_id]
pair = [by_id[pid], spk]

sys_cold, usr_cold = _prompts(spk, pair)
check("WC7a cold outdoors without coats injects compact cold note into user_prompt",
      "It is cold outdoors (" in usr_cold and "winter coat or cloak" in usr_cold,
      usr_cold[:400])
check("WC7b cold note never enters system_prompt (KV prefix clean)",
      "It is cold outdoors (" not in sys_cold)

# Put winter coats on both -> cold note disappears & system_prompt stays byte-identical!
wc.on_move(conn, pid, indoor_id, outdoor_id, is_player=True, now_min=720)
wc.on_move(conn, npc_id, indoor_id, outdoor_id, is_player=False, now_min=720)
sys_clad, usr_clad = _prompts(spk, pair)
check("WC7c with winter coats on, cold note disappears",
      "It is cold outdoors (" not in usr_clad)
check("WC7d system_prompt is byte-identical between uncloaked and cloaked turns",
      sys_cold == sys_clad)

# Indoors in January without coats -> no cold note.
_strip_outer(pid)
_strip_outer(npc_id)
check("WC7e indoors in cold without coats produces empty cold_prompt_note",
      wc.cold_prompt_note(conn, npc_id, indoor_id, now_min=720, player_cid=pid) == "")

# ---------------------------------------------------------------------------
# WC8: Satchel invariant (/api/inventory lists no garment)
# ---------------------------------------------------------------------------
satchel_ids = {it["id"] for it in inventory_api._items_of(pid)}
check("WC8 winter_coat does not leak into raw /api/inventory satchel list",
      outer_out["item_id"] not in satchel_ids)

print(f"\nSUMMARY: {len(PASSED)} passed, {len(FAILED)} failed")
sys.exit(1 if FAILED else 0)
