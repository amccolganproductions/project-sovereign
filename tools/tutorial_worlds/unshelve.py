"""Copy a shelved template back into backend/worlds under a new id (for a second bake pass).

  backend/.venv/Scripts/python.exe tools/tutorial_worlds/unshelve.py --template tutoria --wid tutoria-figs1122 [--cast <template_cast.json>]

Shelving drops template_cast.json, so a bake that must carve figures again needs one: pass --cast
(e.g. the one kept beside the forged original in the world backups) and it is copied in.
Then run bake.ps1 -Wid <wid> -Name <label>, and shelve.py again.
"""
import argparse, json, os, shutil, sys

ROOT = os.path.abspath(os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", ".."))


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--template", required=True)
    ap.add_argument("--wid", required=True)
    ap.add_argument("--cast", default=None, help="template_cast.json to restore into the world")
    ap.add_argument("--root", default=ROOT)
    a = ap.parse_args()
    src = os.path.join(a.root, "backend", "tutorials", a.template)
    dst = os.path.join(a.root, "backend", "worlds", a.wid)
    if not os.path.isdir(src):
        sys.exit("no template " + src)
    if os.path.exists(dst):
        sys.exit(dst + " exists")
    if os.path.exists(os.path.join(src, "world.kuzu.wal")):
        sys.exit("template has a WAL")
    shutil.copytree(src, dst)
    mp = os.path.join(dst, "meta.json")
    with open(mp, encoding="utf-8") as f:
        m = json.load(f)
    m["id"] = a.wid
    with open(mp, "w", encoding="utf-8", newline="\n") as f:
        json.dump(m, f, indent=2)
    if a.cast:
        if not os.path.isfile(a.cast):
            sys.exit("no cast file " + a.cast)
        shutil.copy2(a.cast, os.path.join(dst, "template_cast.json"))
    print("ready:", a.wid, os.listdir(dst))


if __name__ == "__main__":
    main()
