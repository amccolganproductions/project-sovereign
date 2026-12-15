"""Comments on prompts, left in the prompt editor for Claude to read and answer.

ONE store: bugs/prompt_comments.json in the main checkout (bugs/ is git-ignored,
like the F8 bug inbox beside it). The prompt editor writes it through
prompt_editor_api; Claude reads and answers it with this module's command line:

    backend/.venv/Scripts/python.exe backend/prompt_comments.py list [--all]
    backend/.venv/Scripts/python.exe backend/prompt_comments.py show <id>
    backend/.venv/Scripts/python.exe backend/prompt_comments.py reply <id> <file-with-reply-text>
    backend/.venv/Scripts/python.exe backend/prompt_comments.py resolve <id>

A comment is anchored to the text it was made on by a QUOTE plus a little
context either side, never by offsets: the previewed prompt changes with every
edit, character and scenario, and a quote can still be found after them.
The file is re-read on every call, so a reply written here while the editor is
open shows up there on its next poll.
"""

import json
import os
import sys
import threading
import time
import uuid

BACKEND_DIR = os.path.dirname(os.path.abspath(__file__))
REPO_DIR = os.path.dirname(BACKEND_DIR)
# (a test points SOVEREIGN_PROMPT_COMMENTS at a scratch file, never at the real store)
STORE_PATH = (os.environ.get("SOVEREIGN_PROMPT_COMMENTS")
              or os.path.join(REPO_DIR, "bugs", "prompt_comments.json"))

_LOCK = threading.Lock()

QUOTE_MAX = 4000
CONTEXT_MAX = 120
TEXT_MAX = 20000
AUTHORS = ("user", "claude")
STATUSES = ("open", "resolved")


def _now():
    return time.strftime("%Y-%m-%d %H:%M:%S")


def _load():
    try:
        with open(STORE_PATH, "r", encoding="utf-8") as f:
            data = json.load(f)
    except FileNotFoundError:
        return {"comments": []}
    if not isinstance(data, dict) or not isinstance(data.get("comments"), list):
        raise ValueError(f"{STORE_PATH} is not a comment store")
    return data


def _save(data):
    os.makedirs(os.path.dirname(STORE_PATH), exist_ok=True)
    tmp = STORE_PATH + ".tmp"
    with open(tmp, "w", encoding="utf-8", newline="\n") as f:
        json.dump(data, f, ensure_ascii=False, indent=2)
        f.write("\n")
    os.replace(tmp, STORE_PATH)


def _clip(s, n):
    s = "" if s is None else str(s)
    return s[:n]


def _find(data, cid):
    for c in data["comments"]:
        if c.get("id") == cid:
            return c
    raise KeyError(cid)


def list_comments():
    with _LOCK:
        return _load()["comments"]


def add_comment(*, system, text, quote="", before="", after="", view="full",
                tab=None, tab_name=None, character_id=None,
                character_name=None, scenario=None):
    text = _clip(text, TEXT_MAX).strip()
    if not text:
        raise ValueError("a comment needs some words")
    c = {
        "id": "pc_" + uuid.uuid4().hex[:10],
        "created": _now(),
        "system": _clip(system, 80) or "dialogue",
        "view": _clip(view, 20) or "full",
        "tab": _clip(tab, 120) or None,
        "tab_name": _clip(tab_name, 200) or None,
        "character_id": _clip(character_id, 120) or None,
        "character_name": _clip(character_name, 200) or None,
        "scenario": _clip(scenario, 80) or None,
        "quote": _clip(quote, QUOTE_MAX),
        "before": _clip(before, CONTEXT_MAX),
        "after": _clip(after, CONTEXT_MAX),
        "status": "open",
        "thread": [{"author": "user", "text": text, "at": _now()}],
    }
    with _LOCK:
        data = _load()
        data["comments"].append(c)
        _save(data)
    return c


def add_reply(cid, text, author="user"):
    text = _clip(text, TEXT_MAX).strip()
    if not text:
        raise ValueError("a reply needs some words")
    if author not in AUTHORS:
        raise ValueError(f"author must be one of {AUTHORS}")
    with _LOCK:
        data = _load()
        c = _find(data, cid)
        c["thread"].append({"author": author, "text": text, "at": _now()})
        # the user answering a resolved thread means it is live again
        if author == "user":
            c["status"] = "open"
        _save(data)
    return c


def set_status(cid, status):
    if status not in STATUSES:
        raise ValueError(f"status must be one of {STATUSES}")
    with _LOCK:
        data = _load()
        c = _find(data, cid)
        c["status"] = status
        _save(data)
    return c


def delete_comment(cid):
    with _LOCK:
        data = _load()
        _find(data, cid)
        data["comments"] = [c for c in data["comments"] if c.get("id") != cid]
        _save(data)


# ----------------- command line (Claude's side) -----------------

def _print_comment(c, full=False):
    last = c["thread"][-1]["author"] if c.get("thread") else "user"
    waiting = "AWAITING CLAUDE" if last == "user" else "answered"
    where = " / ".join(x for x in (c.get("system"), c.get("tab_name") or c.get("tab"),
                                   c.get("view")) if x)
    who = ", ".join(x for x in (c.get("character_name"), c.get("scenario")) if x)
    print(f"== {c['id']}  [{c['status']}, {waiting}]  {c['created']}")
    print(f"   where: {where}" + (f"  (previewed as {who})" if who else ""))
    q = c.get("quote") or ""
    if q:
        shown = q if full or len(q) <= 600 else q[:600] + f" ...[{len(q)} chars]"
        print("   quote: " + shown.replace("\n", "\n          "))
    for m in c.get("thread") or []:
        print(f"   {m['author']} ({m['at']}): " + m["text"].replace("\n", "\n      "))
    print()


def _main(argv):
    if hasattr(sys.stdout, "reconfigure"):
        sys.stdout.reconfigure(encoding="utf-8")
    if not argv or argv[0] in ("-h", "--help"):
        print(__doc__)
        return 0
    cmd = argv[0]
    if cmd == "list":
        cs = list_comments()
        if "--all" not in argv:
            cs = [c for c in cs if c.get("status") == "open"]
        if not cs:
            print("no comments" if "--all" in argv else "no open comments")
        for c in cs:
            _print_comment(c)
        return 0
    if cmd == "show" and len(argv) == 2:
        _print_comment(_find({"comments": list_comments()}, argv[1]), full=True)
        return 0
    if cmd == "reply" and len(argv) == 3:
        # the reply text comes from a FILE: a long answer with quotes and
        # apostrophes does not survive a shell argument
        with open(argv[2], "r", encoding="utf-8") as f:
            text = f.read()
        add_reply(argv[1], text, author="claude")
        print(f"replied to {argv[1]}")
        return 0
    if cmd == "resolve" and len(argv) == 2:
        set_status(argv[1], "resolved")
        print(f"resolved {argv[1]}")
        return 0
    print(__doc__)
    return 2


if __name__ == "__main__":
    sys.exit(_main(sys.argv[1:]))
