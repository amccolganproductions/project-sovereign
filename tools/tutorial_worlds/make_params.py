"""Write the two re-forge params files (user 11-21: make the tutorial worlds opposites)
and validate them with the wizard's own WorldGenParams, without forging."""
import copy, json, os, sys
REPO = r"C:\Users\afoot\Documents\Project Sovereign"
os.chdir(os.path.join(REPO, "backend")); sys.path.insert(0, os.getcwd())
from db import world_params as w

out_dir = os.path.dirname(os.path.abspath(__file__))
old_a = json.load(open(os.path.join(REPO, "backend/tutorials/tutoria/params.json"), encoding="utf-8"))
old_b = json.load(open(os.path.join(REPO, "backend/tutorials/tutrix/params.json"), encoding="utf-8"))

# TUTORIA - the small, gentle start: a young unwed Count of one county.
a = copy.deepcopy(old_a)
a["map"] = {"width": 1600, "height": 900, "num_counties": 60, "num_duchies": 6, "num_kingdoms": 2}
a["world_faith_mix"] = "historical"
p = a["player"]
p.update(age=20, gender="Male", marital_status="single", religion_id="rel_catholic",
         realm_religion_id="rel_catholic", ruler_tier="Count", starting_wealth="modest",
         scandal_level="sleepy", romantic_past="none", capital_name="Firstina",
         traits=["Honest", "Diligent", "Shy"], hidden_traits=[], physical_traits=[],
         family_preset="custom", spouse={})
p["family_custom"] = {"father": True, "mother": True, "brothers": 1, "sisters": 1,
                      "children": 0, "concubines": 0, "twin": "none",
                      "father_age": 47, "mother_age": 41, "brother_ages": [17],
                      "sister_ages": [15], "child_ages": [], "child_parents": [],
                      "lover_child_known": None}
p["tastes"] = {"body_type": "slender", "age_min": 18, "age_max": 28}

# TUTRIX - the big, scandalous kingdom: a widowed Norse Queen with two small children.
b = copy.deepcopy(old_b)
b["map"] = {"width": 1600, "height": 900, "num_counties": 150, "num_duchies": 15, "num_kingdoms": 4}
b["world_faith_mix"] = "chaos"
q = b["player"]
q.update(age=34, gender="Female", marital_status="widowed", religion_id="rel_norse",
         realm_religion_id="rel_norse", ruler_tier="King", starting_wealth="rich",
         scandal_level="lurid", romantic_past="fate", capital_name="Primerose",
         traits=["Ambitious", "Witty", "Paranoid"], hidden_traits=["Adulterer"],
         physical_traits=[], family_preset="custom", spouse={})
q["family_custom"] = {"father": False, "mother": False, "brothers": 0, "sisters": 0,
                      "children": 2, "concubines": 0, "twin": "none",
                      "father_age": None, "mother_age": None, "brother_ages": [],
                      "sister_ages": [], "child_ages": [9, 6], "child_parents": [],
                      "lover_child_known": None}
q["tastes"] = {"body_type": "broad", "age_min": 25, "age_max": 45}

for name, data in (("tutoria", a), ("tutrix", b)):
    try:
        params = w.WorldGenParams.from_json(data)
        if hasattr(params, "validate"):
            params.validate()
        print(f"{name}: VALID  tier={params.player.ruler_tier} age={params.player.age} "
              f"faith={params.player.religion_id} map={params.map}")
    except Exception as e:
        print(f"{name}: INVALID - {e}")
    with open(os.path.join(out_dir, f"params_{name}.json"), "w", encoding="utf-8", newline="\n") as f:
        json.dump(data, f, indent=2)
