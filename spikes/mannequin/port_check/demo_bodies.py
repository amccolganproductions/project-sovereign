"""Four synthetic bodies at the extremes our 20 Deepford souls never reach.

Nobody in the sampled twenty is obese, starved or pregnant, so the real cohort
cannot show whether Anny covers the ends of the range. These four are hand-written
sheets in exactly the physique.py vocabulary -- not from the world db -- and they
are flagged `synthetic` so the viewer says so.
"""


def _sheet(**kw):
    base = dict(body_shape="average", body_fat="average", shoulders="average",
                chest="average", arms="average", waist="average", hips="average",
                legs="proportionate", feet="average", bust=None, face_shape="oval",
                complexion="fair", eye_colour="brown", eye_shape="almond",
                hair_colour="brown", hair_length="short")
    base.update(kw)
    return base


def _body(name, gender, age, h, bmi, why, pregnant=0.0, **sheet):
    p = _sheet(**sheet)
    p["height_cm"] = h
    p["weight_kg"] = round(bmi * (h / 100.0) ** 2, 1)
    return {
        "cid": f"demo_{name.lower().replace(' ', '_')}",
        "name": name, "gender": gender, "age": age, "roles": ["demonstration"],
        "physical_traits": [], "is_noble": False, "physique": p,
        "pregnant": pregnant, "synthetic": True,
        "physical_description": why,
        "clothing": "",
    }


DEMOS = [
    _body("A stout reeve", "Male", 45, 172, 33.0,
          "Obesity, which the first pass reported as out of range. It was not: "
          "the fat lives in the local controls, not the weight slider.",
          body_shape="stout", body_fat="stout-fat", waist="heavy", hips="wide",
          chest="barrel", arms="thick", shoulders="broad", face_shape="round",
          feet="large"),
    _body("A famine-gaunt cottar", "Male", 40, 170, 15.0,
          "The starved end. BMI 15 sits below physique.py's own floor of 17.",
          body_shape="slight", body_fat="gaunt", waist="narrow", hips="narrow",
          chest="flat", arms="thin", shoulders="sloped", face_shape="gaunt"),
    _body("A woman near her time", "Female", 27, 160, 26.5,
          "stomach-pregnant-incr at full strength. physique.py rolls no pregnancy "
          "flag, so nothing in the game drives this yet -- but the control works.",
          pregnant=1.0, body_fat="soft", waist="heavy", hips="wide",
          bust="full", face_shape="oval"),
    _body("A vast old lord", "Male", 62, 175, 38.0,
          "The far end, to see where it stops reading as a body.",
          body_shape="stout", body_fat="stout-fat", waist="heavy", hips="wide",
          chest="barrel", arms="thick", shoulders="broad", face_shape="round",
          feet="large"),
]
