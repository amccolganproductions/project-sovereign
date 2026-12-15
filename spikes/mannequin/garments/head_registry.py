"""The HEAD items -- hair, beards, head coverings and the painted-face option
-- for garments.REGISTRY (registered from garments/__init__.py). Each is an
ordinary garment module: one module per style, authored on the neutral and
bound to the head (and the neck and torso for what hangs past it). Shared
cutting lives in headkit.py (the head's frame, columns, grids, curls),
hairmass.py (hair and beards as carved masses), hairkit.py (the profiles and
the pieces under a coif), plaitkit.py (plaits), beardkit.py (beards on the
real jaw) and coverkit.py (veils, coif, hoods), none of which is registered."""
from . import (hair_shorn, hair_cropped, hair_bowl, hair_rolled_bob, hair_tonsure,
               hair_long_loose, hair_braids_coiled, hair_plait, hair_plaits, hair_crown_braid,
               beard_moustache,
               beard_short_beard, beard_pointed_beard, beard_forked_beard, beard_full_beard,
               beard_long_beard, beard_braided_beard, face_paint, veil_wimple, veil, coif,
               chaperon, cowl, barbette_fillet,
               # 2026-11-14: the carved hats, helms and clerical caps (Carbon, integrated)
               bycocket, feather_hat, straw_hat, kam_hat, mitre, priests_cap, kippah, turban,
               soroka, bascinet, kettle_hat, great_helm)

HEAD_REGISTRY = {m.ID: m for m in (
    hair_shorn, hair_cropped, hair_bowl, hair_rolled_bob, hair_tonsure, hair_long_loose,
    hair_braids_coiled, hair_plait, hair_plaits, hair_crown_braid,
    beard_moustache, beard_short_beard, beard_pointed_beard, beard_forked_beard, beard_full_beard,
    beard_long_beard, beard_braided_beard, face_paint,
    veil_wimple, veil, coif, chaperon, cowl, barbette_fillet,
    bycocket, feather_hat, straw_hat, kam_hat, mitre, priests_cap, kippah, turban,
    soroka, bascinet, kettle_hat, great_helm)}

# 2026-12-10 lane P1: the hats (round_cap.py is their kit, not registered; ermine_tails is the
# cap of estate's black tails, added by head_plan.HEAD_EXTRA_PARTS and never mapped)
from . import felt_cap, doctors_cap, pilgrim_hat, beaver_hat, fur_hat, cap_of_estate, ermine_tails  # noqa: E402
HEAD_REGISTRY.update({m.ID: m for m in (felt_cap, doctors_cap, pilgrim_hat, beaver_hat, fur_hat,  # 2026-12-10 lane P1
                                        cap_of_estate, ermine_tails)})
# 2026-12-10 lane P2: the soft head coverings and the crespine (wardrobe variety)
from . import kerchief, mail_coif, khimar, goffered_veil, boqta, jewelled_crespine  # noqa: E402  # 2026-12-10 lane P2
HEAD_REGISTRY.update({m.ID: m for m in (kerchief, mail_coif, khimar, goffered_veil, boqta,  # 2026-12-10 lane P2
                                        jewelled_crespine)})  # 2026-12-10 lane P2
# 2026-12-10 lane H1: the women's knot, face plaits, half-up and Norse knot, and the loose collar hair
from . import hair_chignon, hair_face_plaits, hair_half_up, hair_norse_knot, hair_collar_loose  # noqa: E402  # 2026-12-10 lane H1
HEAD_REGISTRY.update({m.ID: m for m in (hair_chignon, hair_face_plaits, hair_half_up, hair_norse_knot,
                                        hair_collar_loose)})  # 2026-12-10 lane H1
# 2026-12-10 lane H2: men's hair (and the fringe crop for all)
from . import hair_fringe_crop, hair_queue, hair_kegul, hair_forelock, hair_sidelocks  # noqa: E402
HEAD_REGISTRY.update({m.ID: m for m in (hair_fringe_crop, hair_queue, hair_kegul, hair_forelock,  # 2026-12-10 lane H2
                                        hair_sidelocks)})
