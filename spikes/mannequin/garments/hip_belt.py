"""hip_belt -- the fourteenth-century knightly belt (catalogue: slot belt,
men): LOW on the hips, horizontal, a little heavy -- a broad band with a
raised middle (its plaques) and a heavier clasp at the centre front, worn
over the cotehardie or the jupon where the skirt springs from the hips.
See belting.py for how a belt is built, fitted and weighted."""
from . import belting
from .base import LEG_L, LEG_R, PELVIS

ID = "hip_belt"
WHO = "men"

SLOT = "belt"
LAYER = 2.5                    # over every body/over garment (<= 2), under a cloak (3);
                               # below 3 so fit's cloak-only arms-down check never moves it
OPAQUE = True
# bound like the skirt top it sits on (hang, from both legs and the pelvis),
# so it takes the same weights: surface-bound to the torso it stayed put when
# the figure sat while the cloth under it went forward with the thighs
BIND = {k: ("hang1", (LEG_L, LEG_R, PELVIS)) for k in belting.BIND}
SKIRT_ZONES = belting.SKIRT_ZONES
fit_over = belting.fit_over
weights = belting.weights


def params_for(layer):
    return {}


def author(body, params):
    return belting.author_belt(body, body.joint("hips")[1] - 0.004, 0.046, cols=24, ease=0.014,
                               bulge=0.004, clasp=0.007, lip_roll=0.004, lip_depth=0.008)
