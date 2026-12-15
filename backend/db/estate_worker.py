"""(PLAN_ESTATES E5d) THE ESTATE PLANNER WORKER: one process, one job at a time (db/estate starts it on first need).

It reads pickled jobs (fort_id, name, setting, inputs) on stdin and answers each with a pickled ("ok", result) or
("err", exception) on stdout: estate._solve - castle_plan.solve_inputs and the estate laid - in a process of its own,
so its stdout redirects, module caches and numpy / shapely state are never the server's. No Kuzu, nothing written.
Its prints go to stderr (the server hands it its own log). It ends when its stdin closes (the server gone)."""
import os
import pickle
import sys

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))


def main():
    # (review S1) the answers on a handle of their own, buffered (a write is whole); fd 1 itself pointed at stderr, so
    # no print - Python's, sys.__stdout__'s or a C library's - ever lands in the answer pipe
    inp, out = sys.stdin.buffer, os.fdopen(os.dup(1), "wb")
    sys.stdout.flush()
    try:
        os.dup2(2, 1)
    except OSError:          # (no stderr at all: fd 1 closed rather than left on the pipe)
        os.close(1); sys.stderr = None
    if sys.stderr is None: sys.stderr = open(os.devnull, "w", encoding="utf-8", errors="replace")
    elif hasattr(sys.stderr, "reconfigure"): sys.stderr.reconfigure(encoding="utf-8", errors="replace")
    sys.stdout = sys.stderr
    from db import castle_site, estate
    print(f"[estate-worker] up (pid {os.getpid()})", flush=True)
    while True:
        try:
            job = pickle.load(inp)
        except EOFError:
            return
        try:
            ans = ("ok", estate._solve(*job))
            data = pickle.dumps(ans, protocol=pickle.HIGHEST_PROTOCOL)
        except BaseException as exc:          # (a result or an exception that will not pickle goes as its repr)
            try:
                data = pickle.dumps(("err", exc), protocol=pickle.HIGHEST_PROTOCOL)
            except Exception:
                data = pickle.dumps(("err", RuntimeError(repr(exc))), protocol=pickle.HIGHEST_PROTOCOL)
        finally:
            castle_site._PACKETS.clear()
        out.write(data)
        out.flush()
        sys.stderr.flush()


if __name__ == "__main__":
    main()
