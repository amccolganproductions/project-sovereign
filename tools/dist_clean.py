"""Remove what a smoke test wrote into a dist (worlds, pointers, logs, ComfyUI scratch, bug reports).

  backend/.venv/Scripts/python.exe tools/dist_clean.py --dist "C:/.../Sovereign-dist-9"

Prints each removal, then what is left (worlds, tutorials, WAL check). Run on a dist before zipping.
"""
import argparse, glob, os, shutil, sys


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--dist", required=True)
    D = os.path.abspath(ap.parse_args().dist)
    if not os.path.isfile(os.path.join(D, "Play Sovereign.bat")):
        sys.exit("%s is not a distributable (no Play Sovereign.bat)" % D)
    W = os.path.join(D, "backend", "worlds")
    gone = []
    for name in os.listdir(W) if os.path.isdir(W) else []:   # the tutorial world the test started
        p = os.path.join(W, name)
        if os.path.isdir(p):
            shutil.rmtree(p)
            gone.append(p)
    for f in ("active_world.json", "machine_settings.json", "llama_runtime.json", "install_id.txt"):
        p = os.path.join(W, f)
        if os.path.exists(p):
            os.remove(p)
            gone.append(p)
    for p in [os.path.join(D, "backend", "llama_server_log.txt"), os.path.join(D, "backend", "comfy_log.txt"),
              os.path.join(D, "API_KEYS.json")] + glob.glob(os.path.join(D, "logs", "*")) \
              + glob.glob(os.path.join(D, "backend", "models", "*.part")):
        if os.path.isfile(p):
            os.remove(p)
            gone.append(p)
    p = os.path.join(D, "bugs")
    if os.path.isdir(p):
        shutil.rmtree(p)
        gone.append(p)
    for sub in ("output", "temp", "user", "input"):          # ComfyUI scratch: keep the empty folders
        d = os.path.join(D, "ComfyUI", sub)
        for name in os.listdir(d) if os.path.isdir(d) else []:
            p = os.path.join(d, name)
            shutil.rmtree(p) if os.path.isdir(p) else os.remove(p)
            gone.append(p)
    for g in gone:
        print("removed", g)
    print("left in worlds:", os.listdir(W) if os.path.isdir(W) else [])
    T = os.path.join(D, "backend", "tutorials")
    print("tutorials:", os.listdir(T) if os.path.isdir(T) else [])
    for t in os.listdir(T) if os.path.isdir(T) else []:
        print(t, "wal:", os.path.exists(os.path.join(T, t, "world.kuzu.wal")))


if __name__ == "__main__":
    main()
