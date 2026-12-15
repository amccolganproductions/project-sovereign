"""Kuzu query census for a probe: top queries by time, base vs head.

  python query_census.py run <probe_name> <out_dir>            # run_probes --probe at -j 1
  python query_census.py diff <base_dir> <head_dir> <probe> [N]  # top N by added seconds

Uses PYTHONPATH + usercustomize (census_site/), so run_probes.py is unchanged
and the same tool measures an older commit's tree (copy census_site there or
point CENSUS_SITE at it). CENSUS_PY overrides the interpreter.
"""
import glob, json, os, subprocess, sys

HERE = os.path.dirname(os.path.abspath(__file__))


def run(probe, out_dir, root=None):
    """Run in-process: import THIS tree's run_probes, patch run_child to put
    census_site first on the child's PYTHONPATH, then run its main()."""
    root = root or os.getcwd()
    os.environ["SOVEREIGN_QUERY_CENSUS"] = out_dir
    site = os.environ.get("CENSUS_SITE") or os.path.join(HERE, "census_site")
    sys.path.insert(0, os.path.join(root, "backend", "db"))
    import run_probes
    orig = run_probes.run_child

    def patched(cmd, cwd, env, timeout):
        env["PYTHONPATH"] = site + os.pathsep + env.get("PYTHONPATH", "")
        return orig(cmd, cwd, env, timeout)
    run_probes.run_child = patched
    sys.argv = ["run_probes.py", "--probe", probe, "-j", "1"]
    os.chdir(root)
    run_probes.main()


def load(d, probe):
    tot = {}
    for f in glob.glob(os.path.join(d, f"census_{probe}_*.json")):
        for k, (n, s) in json.load(open(f)).items():
            a = tot.setdefault(k, [0, 0.0])
            a[0] += n
            a[1] += s
    return tot


def diff(base, head, probe, top=15):
    b, h = load(base, probe), load(head, probe)
    print(f"{probe}: base {sum(v[0] for v in b.values())} calls {sum(v[1] for v in b.values()):.1f}s | "
          f"head {sum(v[0] for v in h.values())} calls {sum(v[1] for v in h.values()):.1f}s")
    rows = []
    for k in set(b) | set(h):
        bn, bs = b.get(k, (0, 0.0))
        hn, hs = h.get(k, (0, 0.0))
        rows.append((hs - bs, bn, bs, hn, hs, k))
    rows.sort(reverse=True)
    for d, bn, bs, hn, hs, k in rows[:top]:
        print(f"{d:+7.2f}s  base {bn:6d}/{bs:6.2f}s  head {hn:6d}/{hs:6.2f}s  {k[:200]}")


if __name__ == "__main__":
    if sys.argv[1] == "run":
        run(sys.argv[2], sys.argv[3])
    else:
        diff(sys.argv[2], sys.argv[3], sys.argv[4], int(sys.argv[5]) if len(sys.argv) > 5 else 15)
