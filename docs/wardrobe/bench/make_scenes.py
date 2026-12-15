"""Write the look-bench scenes file for the wardrobe stills (clothes-values
phase 2, docs/clothes_values_plan.md surfaces A and C).

    <MAIN>/backend/.venv/Scripts/python.exe docs/wardrobe/bench/make_scenes.py <out.json>
    <MAIN>/backend/.venv/Scripts/python.exe game/tools/look_bench.py --scenes <out.json> \\
        --backend-port 8093 --vite-port 5223 --out docs/wardrobe/shots

World: the probe testbed (blackwatergard-392a3f). The lord (Count Ketil)
stands in his solar — the room he sleeps in, so his chest is here — with his
wife (Fiona) beside him. Four shots, UI up:

  wardrobe_chamber  the WardrobePanel opened the chamber's way ("Change
                    clothes"): the cloak place chosen, a different cloak
                    picked, the preview's sentence
  do_drawer         a parley with Fiona (opened on the panel directly: no LLM
                    here), the Do drawer with Dress / Undress / Dress again
  undress_confirm   Undress clicked in company: "Undress here, before …?"
  wardrobe_parley   Dress clicked: the wardrobe over the parley, only what is
                    within reach
"""
import json
import math
import sys

FORT = "loc_b1ab6a96-0802-4caa-8a2f-e04e534fedb1"     # Cinderfall Keep
WIFE = "e108899f-0700-40de-a8e2-99c4920118a6"         # Fiona of Cinderfall
WIFE_NAME = "Fiona of Cinderfall"
HP = math.pi / 2

LIB = r"""
const WIFE = '%s';
const WIFE_NAME = '%s';
const S = window.__sovereign;
const D = S.dialogue();
const sleep = (ms) => new Promise((r) => setTimeout(r, ms));
const until = async (sel, n = 60) => {
  for (let i = 0; i < n && !document.querySelector(sel); i++) await sleep(250);
  return document.querySelector(sel);
};
const W = await import('/src/ui/WardrobePanel.ts');
const wd = W.wardrobePanel();
wd.close();
const parley = async () => {
  if (D.isOpen) D.close?.();
  D.open({ id: WIFE, name: WIFE_NAME }, {
    onSend: () => {}, onLeave: () => {}, onInspect: () => {},
  });
  D.setRoster([{ cid: WIFE, name: WIFE_NAME }]);
  D.addNarration?.('(You turn to your wife.)');
  await sleep(700);
  const tab = await until('.dlg-tab-do');
  tab.click();
  await sleep(1800);          // the drawer asks the server about Dress again
};
const tile = (label) => [...document.querySelectorAll('.dlg-drawer .dlg-tile')]
  .find((b) => b.textContent.trim() === label);
""" % (WIFE, WIFE_NAME)

CHAMBER = LIB + r"""
wd.open(D.api, { mode: 'chamber' });
await until('.wardrobe-panel .wd-card');
await sleep(600);
const place = [...document.querySelectorAll('.wd-place')]
  .find((b) => /Cloak or coat/.test(b.textContent))
  ?? [...document.querySelectorAll('.wd-place')].find((b) => /Main garment/.test(b.textContent));
if (place) { place.click(); await sleep(400); }
const pick = [...document.querySelectorAll('.wd-card:not(.away):not(.wd-none):not(.chosen)')][0];
if (pick) { pick.click(); await sleep(1600); }
console.info('[wardrobe-bench] chamber ' + document.querySelectorAll('.wd-card').length + ' cards');
"""

DRAWER = LIB + r"""
await parley();
console.info('[wardrobe-bench] drawer tiles: ' + [...document.querySelectorAll('.dlg-drawer .dlg-tile')].map((b) => b.textContent.trim()).join(', '));
"""

CONFIRM = LIB + r"""
await parley();
const u = tile('Undress');
if (!u) throw new Error('no Undress tile');
u.click();
await until('.dlg-undress-confirm');
await sleep(500);
"""

OVER_PARLEY = LIB + r"""
await parley();
const d = tile('Dress');
if (!d) throw new Error('no Dress tile');
d.click();
await until('.wardrobe-panel .wd-card');
await sleep(600);
const place = [...document.querySelectorAll('.wd-place')].find((b) => /Main garment/.test(b.textContent));
if (place) { place.click(); await sleep(400); }
"""


# PHASE 3 (surfaces B and D).
#   pack_tab     Ketil's Solar with his page (Miles Marsh) beside him: the
#                wardrobe's Pack for the road tab, two pieces packed.
#   other_chest  Sarra's Chamber (Sarra and her handmaid sleep there; not his
#                own), his wife standing by as the watcher: the chest opened
#                the way its pick's "Open …'s chest" does.
PAGE = "fce88177-0b57-4fb1-98ab-171ec55ec2be"          # Miles Marsh, his page

PACK = LIB + r"""
wd.open(D.api, { mode: 'chamber' });
await until('.wardrobe-panel .wd-card');
await sleep(600);
const tab = document.querySelector('.wd-tab-pack');
console.info('[wardrobe-bench] pack tab disabled=' + tab.disabled + ' title=' + tab.title);
tab.click();
await sleep(500);
for (let i = 0; i < 3; i++) {
  const b = document.querySelector('.wd-pack-chest .wd-pack-move:not(:disabled)');
  if (!b) break;
  b.click();
  await until('.wd-pack-chest .wd-pack-move:not(:disabled)', 40);
  await sleep(300);
}
console.info('[wardrobe-bench] roll ' + document.querySelectorAll('.wd-pack-roll .wd-pack-row').length);
"""

CHEST = LIB + r"""
const room = await D.api.room().catch(() => null);
console.info('[wardrobe-bench] chest here: ' + JSON.stringify(room && room.chest));
const C = await import('/src/ui/ChestPanel.ts');
C.chestPanel().open(D.api, (room && room.chest && room.chest.open_label) || 'Chest');
await until('.wd-chest .wd-chest-row');
await sleep(800);
"""


def pose(name, before):
    return {"name": name, "radius": 7.0, "alpha": -HP + 0.4, "beta": 1.0,
            "auto": "player", "showUi": True, "before": before}


def scenes():
    return [
        {"tier": "interior", "keep_of": FORT, "id": None, "standAt": None, "party": [WIFE],
         "key": "solar", "label": "Ketil's Solar", "standRoom": "Solar",
         "poses": [pose("wardrobe_chamber", CHAMBER), pose("do_drawer", DRAWER),
                   pose("undress_confirm", CONFIRM), pose("wardrobe_parley", OVER_PARLEY)]},
        {"tier": "interior", "keep_of": FORT, "id": None, "standAt": None, "party": [PAGE],
         "key": "solar_page", "label": "Ketil's Solar, his page by", "standRoom": "Solar",
         "poses": [pose("pack_tab", PACK)]},
        {"tier": "interior", "keep_of": FORT, "id": None, "standAt": None, "party": [WIFE],
         "key": "sarra", "label": "Sarra's Chamber", "standRoom": "^Sarra's Chamber",
         "poses": [pose("other_chest", CHEST)]},
    ]


if __name__ == "__main__":
    only = set(sys.argv[2].split(",")) if len(sys.argv) > 2 else None
    sc = scenes()
    if only:
        for s in sc:
            s["poses"] = [p for p in s["poses"] if p["name"] in only]
        sc = [s for s in sc if s["poses"]]
    doc = {"world": {"id": "blackwatergard-392a3f"}, "prefetch": [], "scenes": sc}
    with open(sys.argv[1], "w", encoding="utf-8") as f:
        json.dump(doc, f, indent=1)
    print(f"{sum(len(s['poses']) for s in sc)} poses -> {sys.argv[1]}")
