"""
war_judgement_probe - the war AI judges by the battle's own arithmetic (review H3).

A  the margin is spoken back on the banner-ratio scale: _ratio_of_margin
   inverts battle_math's own power (drift guard, no edges)
B  equal banners against a walled defender with a free liege: not declared
C  2x banners against an unwalled, liege-less defender: judged favourable
D  each term bites on its own: walls, a liege's relief, a strong commander
E  the same inputs give the same answer twice (deterministic)
F  the player's own realm is never declared for (control: another ruler is)

PURE: a stub context and patched reads, no world and no DB. Short, no soak.
"""
import os
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.dirname(HERE))
os.environ.setdefault("SOVEREIGN_NO_LLM", "1")

from db import war_engine as we  # noqa: E402
from db import finance_engine  # noqa: E402

PASS = 0
FAIL = 0


def check(label, ok, detail=""):
    global PASS, FAIL
    if ok:
        PASS += 1
        print(f"  ok    {label}")
    else:
        FAIL += 1
        print(f"  FAIL  {label}  {detail}")


class Ctx:
    """The slice of WarContext the declaration judgement reads."""

    def __init__(self, titles, liege=None, rulers=None):
        # titles: {id: (tier, military_strength)}
        self._title = {t: (tier, 0, mil, "", t) for t, (tier, mil) in titles.items()}
        self._liege = dict(liege or {})
        self._ruler = dict(rulers or {})
        self.day_ord = 0

    def realm_top(self, tid):
        cur = tid
        while cur in self._liege:
            cur = self._liege[cur]
        return cur

    def members(self, top):
        return sorted(t for t in self._title
                      if t == top or self._liege.get(t) == top)

    def strength(self, top):
        return sum(self._title[t][2] for t in self.members(top))

    def ruler_of(self, top):
        return self._ruler.get(top)

    def gold(self, top):
        return 10 ** 9

    def truce_between(self, a, b):
        return False

    def faith_of(self, top):
        return None

    def opinion(self, a, b):
        return 0

    def border_pair(self, a, b):
        return (a, b)      # every realm in the fixture touches every other

    def esteem(self, a, b):
        return 0

    def fear(self, a, b):
        return 0

    def title_name(self, t):
        return t


ADDERS = {}
MARTIAL = {}
we._county_adders = lambda conn, top: dict(ADDERS.get(top, {}))
we.martial_of = lambda conn, cid: MARTIAL.get(cid, 10)
finance_engine._load_state = lambda conn: {}


def fresh(titles, liege=None, adders=None, martial=None, player=None):
    ADDERS.clear()
    ADDERS.update(adders or {})
    MARTIAL.clear()
    MARTIAL.update(martial or {})
    ctx = Ctx(titles, liege, {t: "r_" + t for t in titles})
    # whose war title is the player's (the relief plea is his alone); none by default
    ctx._player_war = ("r_" + player, player) if player else (None, None)
    return ctx


def judge(ctx, a, d):
    return we._judged_ratio(None, ctx, a, d)


def main():
    # A  the inverse of battle_math's power ---------------------------------
    print("A  margin back to ratio")
    for r in (0.3, 0.55, 0.8, 1.0, 1.5, 2.0, 3.0):
        p = we.battle_math("x", 0, r * 1000, 1000, 0.0, 0.0)["power"]
        back = we._ratio_of_margin(p)
        check(f"ratio {r} round-trips", abs(back - r) < 0.02, f"{back}")
    check("a huge margin stays finite", we._ratio_of_margin(50.0) > 100
          and we._ratio_of_margin(50.0) < 10 ** 6)
    check("a hopeless margin is zero", we._ratio_of_margin(-50.0) == 0.0)

    # B  equal banners, walled, a free liege ---------------------------------
    print("B  equal banners vs a walled defender with a free liege")
    walled = fresh({"A": ("King", 1000), "L": ("King", 1000), "B": ("Duke", 1000)},
                   liege={"B": "L"}, adders={"B": {"walls": 3}}, player="B")
    old = 1000 / 1000
    r_b = judge(walled, "A", "B")
    f_b = we.strength_factor(r_b, we.MIN_STRENGTH_RATIO)
    f_old = we.strength_factor(old, we.MIN_STRENGTH_RATIO)
    check("the old ratio would have declared", f_old > 0, f"{f_old}")
    check("the judged ratio is below the appetite floor",
          r_b < we.APPETITE_FLOOR_RATIO, f"{r_b:.3f}")
    check("strength factor is zero for every temper",
          all(we.strength_factor(r_b, m) == 0
              for m in (we.APPETITE_FLOOR_RATIO, we.MIN_STRENGTH_RATIO,
                        we.APPETITE_CAP_RATIO)), f"{r_b:.3f}")

    # C  2x banners, unwalled, no liege --------------------------------------
    print("C  2x banners vs an unwalled, liege-less defender")
    open_field = fresh({"A": ("King", 2000), "D": ("King", 1000)})
    r_c = judge(open_field, "A", "D")
    f_c = we.strength_factor(r_c, we.MIN_STRENGTH_RATIO)
    check("judged favourable (ratio above 1.5)", r_c > 1.5, f"{r_c:.3f}")
    check("the strength factor is open (above half)", f_c > 0.5, f"{f_c:.3f}")
    check("far above the walled case", f_c > f_b + 0.5, f"{f_c:.3f} vs {f_b:.3f}")

    # D  each term on its own ------------------------------------------------
    print("D  each term")
    base = judge(fresh({"A": ("King", 1000), "D": ("King", 1000)}), "A", "D")
    with_liege = judge(fresh({"A": ("King", 1000), "L": ("King", 1000),
                              "D": ("Duke", 1000)}, liege={"D": "L"}, player="D"), "A", "D")
    # an AI-vs-AI war is positionless: no plea, no relief host at the walls, so no relief is counted
    ai_liege = judge(fresh({"A": ("King", 1000), "L": ("King", 1000),
                            "D": ("Duke", 1000)}, liege={"D": "L"}), "A", "D")
    ai_free = judge(fresh({"A": ("King", 1000), "D": ("Duke", 1000)}), "A", "D")
    with_walls = judge(fresh({"A": ("King", 1000), "D": ("King", 1000)},
                             adders={"D": {"walls": 2}}), "A", "D")
    strong_cmd = judge(fresh({"A": ("King", 1000), "D": ("King", 1000)},
                             martial={"r_A": 18}), "A", "D")
    weak_cmd = judge(fresh({"A": ("King", 1000), "D": ("King", 1000)},
                           martial={"r_A": 2}), "A", "D")
    check("a liege's relief lowers the attacker's ratio",
          with_liege < base, f"{with_liege:.3f} vs {base:.3f}")
    check("an AI defender's liege is not counted (his relief never reaches an AI field)",
          abs(ai_liege - ai_free) < 1e-9, f"{ai_liege:.3f} vs {ai_free:.3f}")
    check("his walls lower it", with_walls < base,
          f"{with_walls:.3f} vs {base:.3f}")
    check("a better commander raises it",
          strong_cmd > base > weak_cmd, f"{strong_cmd:.3f} {base:.3f} {weak_cmd:.3f}")
    check("the defender holds the ground: even banners judged below even",
          base < 1.0, f"{base:.3f}")

    # E  deterministic ---------------------------------------------------------
    print("E  deterministic")
    one = judge(walled, "A", "B")
    two = judge(fresh({"A": ("King", 1000), "L": ("King", 1000),
                       "B": ("Duke", 1000)}, liege={"B": "L"},
                      adders={"B": {"walls": 3}}, player="B"), "A", "B")
    check("same inputs, same answer (fresh context)", one == two, f"{one} {two}")
    check("same inputs, same answer (cached context)",
          one == judge(walled, "A", "B"))

    # F  the player's realm is never declared for ------------------------------
    print("F  the player is never auto-declared for")
    declared = []
    we._declare_war = lambda conn, ctx, cb_id, a, d, opening, day, ev, **k: \
        declared.append((a, d))
    we._evaluators = lambda conn: ["A", "D"]
    we._appetite_of = lambda conn, ctx, ruler: (we.MIN_STRENGTH_RATIO, 1.0)
    we._religion_facts = lambda conn, day: {}
    we._vals_of = lambda conn, ctx, cid: {}
    we._rivals_of = lambda conn, ctx: {}
    we.h01 = lambda key: 0.0          # every roll passes, so a refusal is the guard's
    real_get = we.war_catalog.get
    we.war_catalog.get = lambda cid: dict(
        real_get(cid), valid=lambda c, x, a, d: [{"goal_title": "g"}])
    we.war_catalog.all_ids = lambda: ["cb_border_raid"]
    field = fresh({"A": ("King", 2000), "D": ("King", 1000)})
    we._player_war_top = lambda conn, ctx: ("someone_else", None)
    we._evaluate_realm(None, field, "A", 100, [], wars=[])
    check("control: another ruler's strong realm declares", declared == [("A", "D")],
          str(declared))
    declared.clear()
    field = fresh({"A": ("King", 2000), "D": ("King", 1000)})
    we._player_war_top = lambda conn, ctx: ("r_A", "A")
    we._evaluate_realm(None, field, "A", 100, [], wars=[])
    check("the player's own realm declares nothing", declared == [], str(declared))
    declared.clear()
    we._player_war_top = lambda conn, ctx: ("r_D", "D")
    field = fresh({"A": ("King", 2000), "D": ("King", 1000)})
    we._evaluate_realm(None, field, "A", 100, [], wars=[])
    check("but the player can still be the target", declared == [("A", "D")],
          str(declared))

    print(f"=== {PASS} passed, {FAIL} failed ===")
    sys.exit(1 if FAIL else 0)


if __name__ == "__main__":
    main()
