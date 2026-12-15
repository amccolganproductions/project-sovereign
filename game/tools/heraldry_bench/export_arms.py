"""Dump one world's arms (houses + titles) with their blazons, for the bench."""
import json, sys
sys.path.insert(0, sys.argv[2])  # the worktree's backend/
import kuzu
from db import heraldry as H

db = kuzu.Database(sys.argv[1]); c = kuzu.Connection(db)
def q(s):
    r = c.execute(s); o = []
    while r.has_next(): o.append(r.get_next())
    return o

out = {"houses": [], "titles": []}
for name, arms in q("MATCH (h:House) RETURN h.name, h.arms ORDER BY h.name"):
    s = json.loads(arms)
    out["houses"].append({"name": name, "arms": s, "blazon": H.blazon(s), "words": H.plain_words(s)})
for tid, tname, tier, arms in q("MATCH (t:TitleNode) RETURN t.id, t.name, t.tier, t.arms ORDER BY t.tier, t.name"):
    if arms:
        s = json.loads(arms)
        out["titles"].append({"id": tid, "name": tname, "tier": tier, "arms": s, "blazon": H.blazon(s)})
# one sample per charge, for the charge sheet
out["charges"] = list(H.CHARGES)
out["families"] = H.CHARGE_FAMILY
json.dump(out, open(sys.argv[3], "w", encoding="utf-8"), ensure_ascii=False)
print(len(out["houses"]), "houses", len(out["titles"]), "titles")
