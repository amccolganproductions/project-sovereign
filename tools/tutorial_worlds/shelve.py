"""Step 3: shelve baked worlds as templates in backend/tutorials/<id>.

  backend/.venv/Scripts/python.exe tools/tutorial_worlds/shelve.py --pair tutoria=<wid> --pair tutrix=<wid>

For each pair: refuse a world with a WAL (not closed cleanly); replace backend/tutorials/<id> with a
clean copy (no *.wal, saves, intro_pending, template_cast.json, *.copying); set the start menu's
blurb (tools/tutorial_worlds/blurbs.json) + last_played=None + status=ready; then MOVE the forged world
out of backend/worlds into the backup folder (else it sits in the player's Load World list).
"""
import argparse, datetime, json, os, shutil, sys

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.abspath(os.path.join(HERE, "..", ".."))
DOCS = os.path.join(os.path.expanduser("~"), "Documents")


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--pair", action="append", required=True, metavar="TEMPLATE=WORLD_ID")
    ap.add_argument("--blurbs", default=os.path.join(HERE, "blurbs.json"))
    ap.add_argument("--root", default=ROOT, help="repo root (default: this script's repo)")
    ap.add_argument("--backup", default=os.path.join(
        DOCS, "sovereign-world-backups", "tutorials-%s-forged" % datetime.date.today().strftime("%Y%m%d")))
    a = ap.parse_args()
    with open(a.blurbs, encoding="utf-8") as f:
        blurbs = json.load(f)
    skip = shutil.ignore_patterns("*.wal", "saves", "intro_pending", "template_cast.json", "*.copying")
    pairs = []
    for p in a.pair:
        tid, _, wid = p.partition("=")
        if not tid or not wid:
            sys.exit("bad --pair %r (want template=world_id)" % p)
        if tid not in blurbs:
            sys.exit("no blurb for %r in %s" % (tid, a.blurbs))
        src = os.path.join(a.root, "backend", "worlds", wid)
        if not os.path.isdir(src):
            sys.exit("no world folder " + src)
        if os.path.exists(os.path.join(src, "world.kuzu.wal")):
            sys.exit("%s has a WAL - it was not closed cleanly; not shelving (tools/fold_wal.py folds it)" % wid)
        pairs.append((tid, wid, src))
    os.makedirs(a.backup, exist_ok=True)
    for tid, wid, src in pairs:
        pdir = os.path.join(src, "assets", "portraits")
        faces = len([f for f in os.listdir(pdir) if f.endswith("_avatar.png")]) if os.path.isdir(pdir) else 0
        dst = os.path.join(a.root, "backend", "tutorials", tid)
        tmp = dst + ".copying"
        shutil.rmtree(tmp, ignore_errors=True)
        shutil.copytree(src, tmp, ignore=skip)
        meta_p = os.path.join(tmp, "meta.json")
        with open(meta_p, encoding="utf-8") as f:
            meta = json.load(f)
        meta.update(tutorial_blurb=blurbs[tid], last_played=None, status="ready")
        with open(meta_p, "w", encoding="utf-8", newline="\n") as f:
            json.dump(meta, f, indent=2)
        shutil.rmtree(dst, ignore_errors=True)
        os.replace(tmp, dst)
        shutil.move(src, os.path.join(a.backup, wid))
        print("%s: shelved from %s (%d faces); forged world moved to %s" % (tid, wid, faces, a.backup))


if __name__ == "__main__":
    main()
