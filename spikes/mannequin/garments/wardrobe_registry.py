"""The WARDROBE lane's garments (Lane B), registered at run time.

    from garments import wardrobe_registry
    wardrobe_registry.register()          # adds them to garments.REGISTRY

Kept out of garments/__init__.py on purpose (another lane edits that file in
parallel); the orchestrator can fold `REGISTRY.update(register())` into it
later. Every module here is bound with wkit.wbuild (the framework's build plus
this lane's trim / carve / hook channels), never garments.build.
"""
import importlib

NAMES = ("gown", "fur_collar", "fur_mantle", "shirt", "overtunic", "placket_tunic", "buckle_belt",
         "pouch", "sword", "jewel_girdle", "cross_pendant", "chain_office", "plate",
         # 2026-11-14: blades, hanging things, aprons and wraps (Carbon, integrated)
         "rondel_dagger", "ballock_dagger", "baselard", "seax", "eating_knife",
         "thor_hammer", "slavic_lunnitsa", "holy_medallion", "pilgrim_badge", "paternoster",
         "pomander", "chatelaine_keys", "linen_apron", "work_apron", "poneva", "lunar_mantlet",
         "baldric",
         "buttoned_gown", "pigeon_pourpoint", "trained_gown", "dagged_houppelande",  # 2026-12-10 lane P4
         # 2026-12-10 lane P3: torso (jack, short cloak, long gown, robe of estate + its ermine cape)
         "jack", "short_cloak", "long_gown", "robe_of_estate", "ermine_cape",
         # 2026-12-10 lane P5: legs and hanging things
         "loose_trousers", "leg_wraps", "penner", "hunting_horn")

WARDROBE = {}


def register():
    from . import REGISTRY
    for n in NAMES:
        if n not in WARDROBE:
            try:
                WARDROBE[n] = importlib.import_module(f"{__package__}.{n}")
            except ModuleNotFoundError as e:
                if e.name != f"{__package__}.{n}":
                    raise
                print(f"wardrobe: {n} not built")
    REGISTRY.update(WARDROBE)
    return WARDROBE
