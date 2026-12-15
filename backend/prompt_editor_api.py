"""Project Sovereign — Universal Prompt Workbench & Editor API.

Provides an interactive workbench for inspecting, editing, hot-reloading,
and live-previewing ALL prompt systems across Project Sovereign.
Can save changes directly back to disk and update running game engines in-memory
without restarting the game.
"""

import ast
import difflib
import importlib
import json
import os
import re
import sys
import time
from typing import Any, Dict, List, Optional, Tuple

import httpx
from fastapi import APIRouter, HTTPException, Request
from fastapi.responses import HTMLResponse, JSONResponse
from pydantic import BaseModel

import prompt_catalog

router = APIRouter()

BACKEND_DIR = os.path.dirname(os.path.abspath(__file__))



class FakeCompletions:
    def __init__(self):
        self.calls = []

    def create(self, **kw):
        self.calls.append(kw)
        class _Resp:
            choices = [type('Choice', (), {'message': type('Msg', (), {'content': '{}', 'reasoning_content': ''})()})()]
        return _Resp()


class FakeClient:
    # The preview runs on the LIVE connection: code that would write to the DB
    # or remember a prompt for a real turn checks this flag and does nothing.
    _is_fake_preview = True

    def __init__(self):
        self.completions = FakeCompletions()
        self.chat = type('C', (), {'completions': self.completions})()


# ----------------- Models -----------------

class PreviewRequest(BaseModel):
    system: Optional[str] = "dialogue"
    character_id: Optional[str] = None
    is_formal: bool = False
    # Legacy dialogue fields
    critical: Optional[str] = None
    rules_head: Optional[str] = None
    rules_tail: Optional[str] = None
    council_rule: Optional[str] = None
    schema_head: Optional[str] = None
    schema_tail: Optional[str] = None
    council_vote_key: Optional[str] = None
    transcript_sample: Optional[str] = None
    # Universal fields dictionary
    fields: Optional[Dict[str, str]] = None
    options: Optional[Dict[str, Any]] = None


class SaveRequest(BaseModel):
    system: Optional[str] = "dialogue"
    fields: Optional[Dict[str, str]] = None
    # Legacy dialogue fields
    critical: Optional[str] = None
    rules_head: Optional[str] = None
    rules_tail: Optional[str] = None
    council_rule: Optional[str] = None
    schema_head: Optional[str] = None
    schema_tail: Optional[str] = None
    council_vote_key: Optional[str] = None


class TestLLMRequest(BaseModel):
    system_prompt: str
    user_prompt: str
    max_tokens: int = 500
    temperature: float = 0.7
    json_mode: bool = True


# ----------------- API Endpoints -----------------

@router.get("/api/prompt-editor/systems")
def get_systems():
    """Returns the full catalog of prompt systems available across the game."""
    return {"systems": prompt_catalog.SYSTEMS_CATALOG,
            "scenarios": [{"id": i, "name": n}
                          for i, n in prompt_catalog.PREVIEW_SCENARIOS]}


@router.get("/api/prompt-editor/config")
def get_config(system: str = "dialogue"):
    """Returns the current prompt strings for the requested system."""
    try:
        cfg = prompt_catalog.get_system_config(system)
        return cfg
    except Exception as e:
        raise HTTPException(status_code=400, detail=str(e))


@router.get("/api/prompt-editor/characters")
def get_characters():
    """Returns list of rich sample characters from the active database."""
    import main
    if not hasattr(main, "conn") or main.conn is None:
        raise HTTPException(status_code=503, detail="Database connection not available in main")

    q = (
        "MATCH (c:Character) "
        "WHERE coalesce(c.is_placeholder, false) = false "
        "  AND coalesce(c.is_dead, false) = false "
        "  AND NOT 'Player' IN c.roles "
        "RETURN c.id, c.name, c.roles, c.is_noble, c.gender, c.dob, "
        "       coalesce(c.visible_traits, []), coalesce(c.stress, 0), coalesce(c.health, 100) "
        "ORDER BY c.is_noble DESC, c.name ASC "
        "LIMIT 80"
    )
    res = main.conn.execute(q)
    chars = []
    while res.has_next():
        row = res.get_next()
        cid, name, roles, is_noble, gender, dob, traits, stress, health = row
        age = "Adult"
        if dob:
            try:
                age = 1066 - dob.year
            except Exception:
                age = "Adult"

        roles_list = roles or []
        cat = "Commoner"
        if is_noble or any(r in ("Liege", "Ruler", "Vassal") for r in roles_list):
            cat = "Noble"
        elif any(r in ("Chancellor", "Steward", "Spymaster", "Marshal", "Chaplain") for r in roles_list):
            cat = "Council"
        elif any(r in ("Household", "Resident", "Attendant", "Page", "Maid", "Cook", "Valet") for r in roles_list):
            cat = "Household"
        elif any(r in ("Knight", "Guard", "Man-at-arms", "Soldier", "Captain") for r in roles_list):
            cat = "Guard"
        elif any(r in ("Priest", "Monk", "Bishop", "Abbot") for r in roles_list):
            cat = "Clergy"

        chars.append({
            "id": cid,
            "name": name,
            "roles": roles_list,
            "category": cat,
            "is_noble": bool(is_noble),
            "gender": gender,
            "age": age,
            "traits": traits or [],
            "stress": stress,
            "health": health,
        })
    return {"characters": chars}


@router.post("/api/prompt-editor/preview")
def generate_preview(req: PreviewRequest):
    """Generates the full prompt for the requested character and system using overrides."""
    import main
    if not hasattr(main, "conn") or main.conn is None:
        raise HTTPException(status_code=503, detail="Database connection not available")

    system_id = req.system or "dialogue"
    fields = dict(req.fields or {})

    # Map legacy dialogue fields if present
    if system_id == "dialogue":
        if req.critical is not None:
            fields["critical"] = req.critical
        if req.council_rule is not None:
            fields["council_rule"] = req.council_rule
        if req.council_vote_key is not None:
            fields["council_vote_key"] = req.council_vote_key
        if req.rules_head is not None:
            fields["rules_head"] = req.rules_head
        if req.rules_tail is not None:
            fields["rules_tail"] = req.rules_tail
        if req.schema_head is not None:
            fields["schema_head"] = req.schema_head
        if req.schema_tail is not None:
            fields["schema_tail"] = req.schema_tail

    try:
        preview = prompt_catalog.generate_system_preview(
            conn=main.conn,
            system_id=system_id,
            character_id=req.character_id,
            fields=fields,
            is_formal=req.is_formal,
            options=req.options or {}
        )
        return preview
    except Exception as e:
        raise HTTPException(status_code=500, detail=f"Preview generation failed: {e}")


@router.post("/api/prompt-editor/save")
def save_config(req: SaveRequest):
    """Saves prompt edits back to disk and updates in-memory live engines."""
    system_id = req.system or "dialogue"
    fields = dict(req.fields or {})

    # Map legacy dialogue fields
    if system_id == "dialogue":
        for k in ("critical", "rules_head", "rules_tail", "council_rule",
                  "schema_head", "schema_tail", "council_vote_key"):
            v = getattr(req, k, None)
            if v is not None and k not in fields:
                fields[k] = v

    ok, msg = prompt_catalog.save_system_config(system_id, fields)
    if not ok:
        # a refusal is the author's to fix (a plain message), not a server fault
        raise HTTPException(status_code=400, detail=msg)

    return {
        "success": True,
        "message": msg,
        "system": system_id,
        "timestamp": time.strftime("%H:%M:%S"),
    }


@router.post("/api/prompt-editor/test-llm")
def test_llm(req: TestLLMRequest):
    """Sends the prompt to the local llama-server on :8080 if running."""
    llama_url = "http://127.0.0.1:8080/v1/chat/completions"
    payload = {
        "model": "default",
        "messages": [
            {"role": "system", "content": req.system_prompt},
            {"role": "user", "content": req.user_prompt}
        ],
        "temperature": req.temperature,
        "max_tokens": req.max_tokens,
        "extra_body": {"thinking_budget_tokens": 0},
    }
    if req.json_mode:
        payload["response_format"] = {"type": "json_object"}

    t0 = time.time()
    try:
        import llm_util
        if llm_util.is_loopback_url(llama_url):
            with llm_util.local_httpx_client(timeout=60.0) as _hc:
                r = _hc.post(llama_url, json=payload)
        else:
            r = httpx.post(llama_url, json=payload, timeout=60.0)
        elapsed_ms = int((time.time() - t0) * 1000)
        if r.status_code == 200:
            data = r.json()
            raw = data["choices"][0]["message"]["content"]
            usage = data.get("usage", {})
            return {
                "online": True,
                "raw": raw,
                "usage": usage,
                "latency_ms": elapsed_ms
            }
        else:
            return {
                "online": False,
                "error": f"The model server returned HTTP {r.status_code}: {r.text}",
                "latency_ms": elapsed_ms
            }
    except Exception as e:
        elapsed_ms = int((time.time() - t0) * 1000)
        return {
            "online": False,
            "error": f"Could not reach the model server on http://127.0.0.1:8080 ({e}). Start the game to test actual generation.",
            "latency_ms": elapsed_ms
        }


# ----------------- Comments (for Claude; store in prompt_comments.py) -----------------

class CommentCreate(BaseModel):
    system: str = "dialogue"
    text: str
    quote: Optional[str] = ""
    before: Optional[str] = ""
    after: Optional[str] = ""
    view: Optional[str] = "full"
    tab: Optional[str] = None
    tab_name: Optional[str] = None
    character_id: Optional[str] = None
    character_name: Optional[str] = None
    scenario: Optional[str] = None


class CommentReply(BaseModel):
    text: str


class CommentStatus(BaseModel):
    status: str


def _comment_call(fn, *a, **kw):
    try:
        return fn(*a, **kw)
    except KeyError:
        raise HTTPException(status_code=404, detail="No such comment (deleted elsewhere?)")
    except ValueError as e:
        raise HTTPException(status_code=400, detail=str(e))


@router.get("/api/prompt-editor/comments")
def get_comments():
    import prompt_comments
    return {"comments": _comment_call(prompt_comments.list_comments),
            "store": prompt_comments.STORE_PATH}


@router.post("/api/prompt-editor/comments")
def create_comment(req: CommentCreate):
    import prompt_comments
    return _comment_call(prompt_comments.add_comment, **req.model_dump())


@router.post("/api/prompt-editor/comments/{cid}/reply")
def reply_comment(cid: str, req: CommentReply):
    import prompt_comments
    # the editor only ever writes as the user; Claude answers from the command line
    return _comment_call(prompt_comments.add_reply, cid, req.text, author="user")


@router.post("/api/prompt-editor/comments/{cid}/status")
def status_comment(cid: str, req: CommentStatus):
    import prompt_comments
    return _comment_call(prompt_comments.set_status, cid, req.status)


@router.delete("/api/prompt-editor/comments/{cid}")
def remove_comment(cid: str):
    import prompt_comments
    _comment_call(prompt_comments.delete_comment, cid)
    return {"deleted": cid}


# ----------------- Interactive UI HTML -----------------

@router.get("/prompt-editor", response_class=HTMLResponse)
def prompt_editor_ui():
    """Serves the complete side-by-side prompt editor & preview workbench for ALL prompt systems."""
    html = r"""<!DOCTYPE html>
<html lang="en">
<head>
    <meta charset="UTF-8">
    <meta name="viewport" content="width=device-width, initial-scale=1.0">
    <title>Prompt Workbench | Project Sovereign</title>
    <link rel="preconnect" href="https://fonts.googleapis.com">
    <link rel="preconnect" href="https://fonts.gstatic.com" crossorigin>
    <link href="https://fonts.googleapis.com/css2?family=Cinzel:wght@600;700;800&family=Inter:wght@400;500;600;700&family=JetBrains+Mono:wght@400;500;600&display=swap" rel="stylesheet">
    <style>
        :root {
            --obsidian: #0b0d11;
            --slate-base: #11151b;
            --slate-panel: #161c24;
            --slate-card: #1c2430;
            --slate-border: #293545;
            --slate-hover: #222c3b;
            --gold-main: #dfb75c;
            --gold-bright: #f3cf7a;
            --gold-dim: #9c7f3b;
            --gold-glow: rgba(223, 183, 92, 0.2);
            --emerald: #10b981;
            --emerald-dim: rgba(16, 185, 129, 0.15);
            --crimson: #ef4444;
            --crimson-dim: rgba(239, 68, 68, 0.15);
            --sky: #38bdf8;
            --text-main: #f1f5f9;
            --text-dim: #94a3b8;
            --text-faint: #64748b;
        }

        * {
            box-sizing: border-box;
            margin: 0;
            padding: 0;
        }

        body {
            font-family: 'Inter', -apple-system, sans-serif;
            background-color: var(--obsidian);
            color: var(--text-main);
            height: 100vh;
            display: flex;
            flex-direction: column;
            overflow: hidden;
        }

        /* Header */
        header {
            height: 58px;
            background: linear-gradient(180deg, #18202b 0%, #121720 100%);
            border-bottom: 1px solid var(--slate-border);
            display: flex;
            align-items: center;
            justify-content: space-between;
            padding: 0 18px;
            flex-shrink: 0;
            z-index: 10;
        }

        .brand-group {
            display: flex;
            align-items: center;
            gap: 12px;
        }

        .brand-seal {
            width: 32px;
            height: 32px;
            background: linear-gradient(135deg, var(--gold-main) 0%, var(--gold-dim) 100%);
            border-radius: 6px;
            display: flex;
            align-items: center;
            justify-content: center;
            font-family: 'Cinzel', serif;
            font-weight: 800;
            color: #0b0d11;
            font-size: 18px;
            box-shadow: 0 2px 8px var(--gold-glow);
        }

        .title-group h1 {
            font-family: 'Cinzel', serif;
            font-size: 15px;
            font-weight: 700;
            letter-spacing: 0.5px;
            color: var(--gold-bright);
        }

        .title-group p {
            font-size: 11px;
            color: var(--text-dim);
            letter-spacing: 0.3px;
        }

        /* System Selector Dropdown */
        .system-selector-group {
            display: flex;
            align-items: center;
            gap: 8px;
            background: #131922;
            padding: 4px 12px;
            border-radius: 6px;
            border: 1px solid var(--slate-border);
        }

        .system-selector-group label {
            font-size: 11.5px;
            font-weight: 600;
            color: var(--gold-bright);
            letter-spacing: 0.3px;
        }

        .system-selector-group select {
            background: var(--slate-card);
            color: var(--text-main);
            border: 1px solid var(--slate-border);
            border-radius: 4px;
            padding: 5px 10px;
            font-size: 12.5px;
            font-weight: 600;
            cursor: pointer;
            outline: none;
            max-width: 320px;
        }

        .system-selector-group select:focus {
            border-color: var(--gold-main);
            box-shadow: 0 0 6px var(--gold-glow);
        }

        .header-actions {
            display: flex;
            align-items: center;
            gap: 10px;
        }

        .status-pill {
            font-size: 11px;
            padding: 4px 10px;
            border-radius: 20px;
            display: flex;
            align-items: center;
            gap: 6px;
            background: var(--slate-card);
            border: 1px solid var(--slate-border);
            color: var(--text-dim);
        }

        .status-dot {
            width: 8px;
            height: 8px;
            border-radius: 50%;
            background: var(--emerald);
            box-shadow: 0 0 6px var(--emerald);
        }

        .status-dot.dirty {
            background: var(--gold-main);
            box-shadow: 0 0 6px var(--gold-main);
        }

        button {
            cursor: pointer;
            font-family: 'Inter', sans-serif;
            font-size: 12px;
            font-weight: 600;
            border-radius: 6px;
            padding: 7px 14px;
            display: flex;
            align-items: center;
            gap: 6px;
            transition: all 0.15s ease;
            outline: none;
            border: 1px solid transparent;
        }

        .btn-gold {
            background: linear-gradient(135deg, var(--gold-main) 0%, var(--gold-dim) 100%);
            color: #0b0d11;
            border-color: var(--gold-bright);
            box-shadow: 0 2px 8px var(--gold-glow);
        }
        .btn-gold:hover {
            background: linear-gradient(135deg, var(--gold-bright) 0%, var(--gold-main) 100%);
            box-shadow: 0 4px 12px var(--gold-glow);
        }
        .btn-gold:disabled {
            opacity: 0.5;
            cursor: not-allowed;
        }

        .btn-secondary {
            background: var(--slate-card);
            color: var(--text-main);
            border-color: var(--slate-border);
        }
        .btn-secondary:hover {
            background: var(--slate-hover);
            border-color: var(--gold-dim);
        }

        .btn-emerald {
            background: linear-gradient(135deg, #10b981 0%, #059669 100%);
            color: #ffffff;
            border-color: #34d399;
            box-shadow: 0 2px 8px rgba(16, 185, 129, 0.3);
        }
        .btn-emerald:hover {
            background: linear-gradient(135deg, #34d399 0%, #10b981 100%);
        }

        /* Workspace Grid */
        .workspace-grid {
            display: flex;
            flex: 1;
            height: calc(100vh - 58px);
            overflow: hidden;
        }

        .pane {
            flex: 1;
            display: flex;
            flex-direction: column;
            overflow: hidden;
            background: var(--slate-base);
        }

        .pane-editor {
            border-right: 1px solid var(--slate-border);
            min-width: 440px;
        }

        .pane-preview .pane-toolbar {
            height: auto; min-height: 48px; flex-wrap: wrap; padding: 6px 14px; row-gap: 6px;
        }
        .pane-preview .pane-toolbar button { white-space: nowrap; }
        .pane-preview .char-select-row { flex-wrap: wrap; row-gap: 6px; }
        .pane-preview {
            background: #0e1217;
            min-width: 460px;
        }

        .pane-toolbar {
            height: 48px;
            background: var(--slate-panel);
            border-bottom: 1px solid var(--slate-border);
            display: flex;
            align-items: center;
            justify-content: space-between;
            padding: 0 14px;
            flex-shrink: 0;
            gap: 12px;
        }

        /* Dynamic Tabs */
        .tab-bar {
            display: flex;
            align-items: center;
            gap: 4px;
            overflow-x: auto;
            max-width: 100%;
        }

        .tab-btn {
            background: transparent;
            color: var(--text-dim);
            border: 1px solid transparent;
            border-radius: 5px;
            padding: 6px 11px;
            font-size: 12px;
            font-weight: 500;
            white-space: nowrap;
        }

        .tab-btn:hover {
            color: var(--text-main);
            background: var(--slate-card);
        }

        .tab-btn.active {
            color: var(--gold-bright);
            background: var(--slate-card);
            border-color: var(--slate-border);
            font-weight: 600;
        }

        /* Grouped section list (a system whose tabs carry a group: the dialogue prompt) */
        .editor-body { display: flex; flex: 1; overflow: hidden; }
        .editor-main { display: flex; flex-direction: column; flex: 1; overflow: hidden; min-width: 0; }
        .section-nav {
            width: 260px; flex-shrink: 0; display: flex; flex-direction: column;
            border-right: 1px solid var(--slate-border); background: var(--slate-panel); overflow: hidden;
        }
        .section-nav[hidden] { display: none; }
        .section-search {
            margin: 8px; padding: 6px 9px; font-size: 12px; font-family: inherit; outline: none;
            background: var(--slate-card); color: var(--text-main);
            border: 1px solid var(--slate-border); border-radius: 5px;
        }
        .section-search:focus { border-color: var(--gold-main); }
        .section-list { overflow-y: auto; flex: 1; padding: 0 6px 12px; }
        .section-group > summary {
            cursor: pointer; list-style: none; display: flex; justify-content: space-between; gap: 8px;
            font-size: 10.5px; letter-spacing: 0.06em; text-transform: uppercase;
            color: var(--text-faint); padding: 9px 6px 4px;
        }
        .section-group > summary::-webkit-details-marker { display: none; }
        .section-group > summary:hover { color: var(--text-dim); }
        .section-group .count { font-variant-numeric: tabular-nums; }
        .section-item {
            display: block; width: 100%; text-align: left; cursor: pointer; font-family: inherit;
            background: transparent; border: 1px solid transparent; border-radius: 5px;
            color: var(--text-dim); font-size: 12px; line-height: 1.35; padding: 5px 8px;
        }
        .section-item:hover { background: var(--slate-card); color: var(--text-main); }
        .section-item.active {
            background: var(--slate-card); border-color: var(--slate-border);
            color: var(--gold-bright); font-weight: 600;
        }
        .section-item.edited::after { content: " \2022"; color: var(--gold-main); }
        .section-item.ro { color: var(--text-faint); }
        .section-empty { padding: 10px 8px; font-size: 12px; color: var(--text-faint); }
        .active-section-label { font-size: 12px; color: var(--text-dim); white-space: nowrap; overflow: hidden; text-overflow: ellipsis; }
        .active-section-label b { color: var(--gold-bright); font-weight: 600; }
        .tab-meta {
            padding: 6px 16px; border-bottom: 1px solid var(--slate-border); flex-shrink: 0;
            display: flex; flex-wrap: wrap; gap: 6px; align-items: center;
            font-size: 11.5px; color: var(--text-dim);
        }
        .tab-meta[hidden] { display: none; }
        .tab-meta .when b { color: var(--text-main); font-weight: 500; }
        .slot-chip {
            font-family: 'JetBrains Mono', Consolas, monospace; font-size: 11px; cursor: pointer;
            padding: 1px 7px; border-radius: 4px;
            background: rgba(56, 189, 248, 0.12); color: var(--sky); border: 1px solid rgba(56, 189, 248, 0.25);
        }
        .slot-chip:hover { border-color: var(--sky); }
        .preview-notice {
            margin-bottom: 12px; padding: 8px 10px; border-radius: 6px; white-space: normal;
            font-family: 'Inter', sans-serif; font-size: 12px; line-height: 1.5;
            background: rgba(223, 183, 92, 0.08); border: 1px solid rgba(223, 183, 92, 0.25); color: var(--gold-main);
        }
        .preview-content mark { background: rgba(223, 183, 92, 0.28); color: var(--gold-bright); border-radius: 2px; }

        /* Comments: highlights in the preview, the floating button, the drawer */
        .preview-content .cmt {
            background: rgba(56, 189, 248, 0.16); border-bottom: 2px solid rgba(56, 189, 248, 0.65);
            cursor: pointer; border-radius: 2px;
        }
        .preview-content .cmt.sec { background: rgba(223, 183, 92, 0.28); color: var(--gold-bright); }
        .preview-content .cmt.focus { background: rgba(56, 189, 248, 0.38); outline: 1px solid var(--sky); }
        .preview-content .sec { background: rgba(223, 183, 92, 0.28); color: var(--gold-bright); border-radius: 2px; }
        #commentFab {
            position: fixed; z-index: 150; display: none;
            background: var(--sky); color: #06121c; border-color: #7dd3fc;
            padding: 5px 10px; font-size: 12px; box-shadow: 0 4px 14px rgba(0,0,0,0.5);
        }
        #commentFab.visible { display: flex; }
        .comment-count {
            font-size: 10.5px; font-variant-numeric: tabular-nums; min-width: 18px; text-align: center;
            padding: 1px 6px; border-radius: 10px; background: var(--slate-base); color: var(--text-dim);
        }
        .comment-count.has-reply { background: var(--sky); color: #06121c; }
        .pane-comments {
            flex: 0 0 360px; min-width: 300px; border-left: 1px solid var(--slate-border);
            background: var(--slate-panel);
        }
        .pane-comments[hidden] { display: none; }
        .pane-comments .comments-toolbar { height: auto; min-height: 48px; flex-wrap: wrap; padding: 6px 10px; row-gap: 6px; }
        .comments-toolbar button { white-space: nowrap; }
        .comments-toolbar h3 {
            font-family: 'Cinzel', serif; font-size: 13px; color: var(--gold-bright); white-space: nowrap;
        }
        .comments-toolbar select { font-size: 11.5px; padding: 4px 6px; max-width: 120px; }
        .comments-toolbar .btn-secondary { padding: 5px 9px; }
        .comments-list { flex: 1; overflow-y: auto; padding: 10px; display: flex; flex-direction: column; gap: 10px; }
        .comments-empty { color: var(--text-faint); font-size: 12px; line-height: 1.6; padding: 6px 4px; }
        .comments-foot {
            padding: 6px 12px; border-top: 1px solid var(--slate-border); font-size: 10.5px; color: var(--text-faint);
            word-break: break-all; flex-shrink: 0;
        }
        .c-card {
            background: var(--slate-card); border: 1px solid var(--slate-border); border-radius: 8px;
            padding: 10px; display: flex; flex-direction: column; gap: 8px; font-size: 12.5px;
        }
        .c-card.resolved { opacity: 0.6; }
        .c-card.flash { border-color: var(--sky); box-shadow: 0 0 0 1px var(--sky); }
        .c-meta { display: flex; flex-wrap: wrap; gap: 4px 8px; align-items: center; font-size: 10.5px; color: var(--text-faint); }
        .c-tag { padding: 1px 6px; border-radius: 4px; border: 1px solid var(--slate-border); color: var(--text-dim); }
        .c-tag.reply { border-color: rgba(56, 189, 248, 0.5); color: var(--sky); }
        .c-tag.waiting { border-color: var(--gold-dim); color: var(--gold-main); }
        .c-quote {
            font-family: 'JetBrains Mono', Consolas, monospace; font-size: 11.5px; line-height: 1.5;
            color: #cbd5e1; white-space: pre-wrap; word-break: break-word;
            border-left: 3px solid rgba(56, 189, 248, 0.6); padding: 4px 8px; background: #0f1318;
            border-radius: 0 4px 4px 0; max-height: 9.5em; overflow: hidden; cursor: pointer;
        }
        .c-quote.open { max-height: none; }
        .c-quote.whole { border-left-color: var(--gold-dim); color: var(--text-dim); font-family: 'Inter', sans-serif; cursor: default; }
        .c-missing { font-size: 11px; color: var(--text-faint); }
        .c-missing button { display: inline; padding: 0; border: none; background: none; color: var(--sky); font-size: 11px; font-weight: 500; text-decoration: underline; }
        .c-msg { line-height: 1.55; white-space: pre-wrap; word-break: break-word; }
        .c-msg .who { display: block; font-size: 10.5px; font-weight: 600; letter-spacing: 0.04em; margin-bottom: 1px; }
        .c-msg.user .who { color: var(--gold-main); }
        .c-msg.claude { border-left: 2px solid var(--sky); padding-left: 8px; }
        .c-msg.claude .who { color: var(--sky); }
        .c-msg .at { font-weight: 400; color: var(--text-faint); margin-left: 6px; }
        .c-actions { display: flex; gap: 6px; flex-wrap: wrap; }
        .c-actions button { padding: 4px 9px; font-size: 11.5px; }
        .c-actions .danger:hover { border-color: var(--crimson); color: var(--crimson); }
        .c-input {
            width: 100%; min-height: 64px; resize: vertical; padding: 7px 9px; border-radius: 6px;
            background: #0f1318; color: var(--text-main); border: 1px solid var(--slate-border);
            font-family: 'Inter', sans-serif; font-size: 12.5px; line-height: 1.5; outline: none;
        }
        .c-input:focus { border-color: var(--sky); }
        .c-composer { border-color: rgba(56, 189, 248, 0.5); }
        .c-hint { font-size: 10.5px; color: var(--text-faint); }

        /* Editor Area */
        .editor-container {
            display: flex;
            flex-direction: column;
            flex: 1;
            position: relative;
            overflow: hidden;
        }

        .editor-header-note {
            padding: 8px 16px;
            background: rgba(223, 183, 92, 0.05);
            border-bottom: 1px solid rgba(223, 183, 92, 0.15);
            font-size: 11.5px;
            color: var(--gold-main);
            display: flex;
            align-items: center;
            justify-content: space-between;
            flex-shrink: 0;
        }

        .code-textarea {
            flex: 1;
            width: 100%;
            height: 100%;
            padding: 16px;
            background: #0f1318;
            color: #e2e8f0;
            border: none;
            outline: none;
            resize: none;
            font-family: 'JetBrains Mono', Consolas, monospace;
            font-size: 13px;
            line-height: 1.6;
            white-space: pre-wrap;
            word-break: break-word;
            tab-size: 4;
        }

        .editor-statusbar {
            height: 28px;
            background: var(--slate-panel);
            border-top: 1px solid var(--slate-border);
            display: flex;
            align-items: center;
            justify-content: space-between;
            padding: 0 14px;
            font-size: 11px;
            color: var(--text-faint);
            flex-shrink: 0;
        }

        /* Right Preview Controls */
        .char-select-row {
            display: flex;
            align-items: center;
            gap: 8px;
            flex: 1;
        }

        select {
            background: var(--slate-card);
            color: var(--text-main);
            border: 1px solid var(--slate-border);
            border-radius: 5px;
            padding: 6px 10px;
            font-size: 12px;
            font-family: inherit;
            outline: none;
            max-width: 240px;
        }
        select:focus {
            border-color: var(--gold-main);
        }

        /* Character Summary Card */
        .char-hero {
            background: linear-gradient(135deg, #182230 0%, #111721 100%);
            border-bottom: 1px solid var(--slate-border);
            padding: 10px 16px;
            display: flex;
            align-items: center;
            justify-content: space-between;
            flex-shrink: 0;
        }

        .char-info-col h2 {
            font-family: 'Cinzel', serif;
            font-size: 14.5px;
            color: var(--gold-bright);
            display: flex;
            align-items: center;
            gap: 8px;
        }

        .char-badges {
            display: flex;
            align-items: center;
            gap: 6px;
            margin-top: 3px;
        }

        .badge {
            font-size: 10.5px;
            padding: 2px 7px;
            border-radius: 4px;
            font-weight: 500;
        }
        .badge-noble { background: rgba(223, 183, 92, 0.15); color: var(--gold-main); border: 1px solid var(--gold-dim); }
        .badge-common { background: rgba(148, 163, 184, 0.15); color: var(--text-dim); border: 1px solid var(--slate-border); }
        .badge-role { background: rgba(56, 189, 248, 0.12); color: var(--sky); border: 1px solid rgba(56, 189, 248, 0.25); }

        /* Metrics Bar */
        .metrics-banner {
            padding: 8px 16px;
            background: var(--slate-panel);
            border-bottom: 1px solid var(--slate-border);
            display: flex;
            align-items: center;
            justify-content: space-between;
            font-size: 11.5px;
            flex-shrink: 0;
            gap: 16px;
        }

        .metric-pill-group {
            display: flex;
            align-items: center;
            gap: 16px;
        }

        .meter-container {
            width: 110px;
            height: 6px;
            background: #1e2633;
            border-radius: 3px;
            overflow: hidden;
            display: inline-block;
            vertical-align: middle;
            margin-left: 6px;
        }
        .meter-fill {
            height: 100%;
            background: var(--emerald);
            transition: width 0.3s ease;
        }
        .meter-fill.warning {
            background: var(--gold-main);
        }
        .meter-fill.danger {
            background: var(--crimson);
        }

        /* Preview Display */
        .preview-content {
            flex: 1;
            padding: 16px 18px;
            overflow-y: auto;
            font-family: 'JetBrains Mono', Consolas, monospace;
            font-size: 12.5px;
            line-height: 1.65;
            color: #cbd5e1;
            background: #0b0e12;
            white-space: pre-wrap;
            word-break: break-word;
        }

        /* Toast */
        #toast {
            position: fixed;
            bottom: 24px;
            right: 24px;
            padding: 12px 20px;
            background: var(--slate-card);
            border: 1px solid var(--gold-main);
            color: var(--text-main);
            border-radius: 8px;
            box-shadow: 0 8px 24px rgba(0,0,0,0.5);
            font-size: 13px;
            font-weight: 500;
            display: flex;
            align-items: center;
            gap: 10px;
            opacity: 0;
            pointer-events: none;
            transition: all 0.25s ease;
            z-index: 100;
        }
        #toast.visible {
            opacity: 1;
            transform: translateY(-4px);
        }

        /* Test LLM Modal */
        .modal-overlay {
            position: fixed;
            top: 0;
            left: 0;
            right: 0;
            bottom: 0;
            background: rgba(0, 0, 0, 0.75);
            display: flex;
            align-items: center;
            justify-content: center;
            z-index: 200;
            opacity: 0;
            pointer-events: none;
            transition: opacity 0.2s ease;
        }
        .modal-overlay.active {
            opacity: 1;
            pointer-events: auto;
        }
        .modal-card {
            background: #141a23;
            border: 1px solid var(--gold-dim);
            border-radius: 10px;
            width: 780px;
            max-width: 92vw;
            max-height: 85vh;
            display: flex;
            flex-direction: column;
            box-shadow: 0 16px 48px rgba(0, 0, 0, 0.7);
            overflow: hidden;
        }
        .modal-header {
            padding: 14px 18px;
            background: var(--slate-panel);
            border-bottom: 1px solid var(--slate-border);
            display: flex;
            align-items: center;
            justify-content: space-between;
        }
        .modal-header h3 {
            font-family: 'Cinzel', serif;
            font-size: 15px;
            color: var(--gold-bright);
            display: flex;
            align-items: center;
            gap: 8px;
        }
        .modal-body {
            padding: 16px 18px;
            overflow-y: auto;
            flex: 1;
            font-family: 'JetBrains Mono', Consolas, monospace;
            font-size: 12.5px;
            line-height: 1.6;
            color: #e2e8f0;
            white-space: pre-wrap;
            word-break: break-word;
            background: #090c10;
        }
        .modal-footer {
            padding: 12px 18px;
            background: var(--slate-panel);
            border-top: 1px solid var(--slate-border);
            display: flex;
            align-items: center;
            justify-content: space-between;
            font-size: 11.5px;
            color: var(--text-dim);
        }
    </style>
</head>
<body>

    <!-- Header -->
    <header>
        <div class="brand-group">
            <div class="brand-seal">S</div>
            <div class="title-group">
                <h1>PROJECT SOVEREIGN</h1>
                <p id="workbenchSubhead">Universal Prompt Workbench</p>
            </div>
        </div>

        <!-- System Selector Dropdown -->
        <div class="system-selector-group">
            <label for="systemSelect">System:</label>
            <select id="systemSelect">
                <!-- Populated dynamically -->
            </select>
        </div>

        <div class="header-actions">
            <div class="status-pill" id="statusPill">
                <span class="status-dot" id="statusDot"></span>
                <span id="statusText">Synced with Code</span>
            </div>

            <button class="btn-secondary" id="btnComments" title="Comments for Claude. Select text in the preview or the editor to comment on it.">
                💬 Comments <span class="comment-count" id="commentCount">0</span>
            </button>
            <button class="btn-secondary" id="btnRevert" title="Revert edits back to code on disk">
                ↺ Revert
            </button>
            <button class="btn-gold" id="btnSave" title="Save changes directly to game code and active engine">
                💾 Save to Game Code
            </button>
        </div>
    </header>

    <!-- Main Workspace -->
    <div class="workspace-grid">

        <!-- LEFT PANE: Prompt Editor -->
        <div class="pane pane-editor">
            <div class="pane-toolbar">
                <div class="tab-bar" id="editorTabBar">
                    <!-- Populated dynamically per system -->
                </div>
            </div>

            <div class="editor-body">
                <nav class="section-nav" id="sectionNav" hidden>
                    <input class="section-search" id="sectionSearch" type="search" placeholder="Find a section, or text in one" autocomplete="off">
                    <div class="section-list" id="sectionList"></div>
                </nav>
                <div class="editor-main">
                    <div class="editor-header-note" id="tabNote">
                        <span id="tabDescription">Loading prompt section...</span>
                        <span id="charCount">0 chars</span>
                    </div>
                    <div class="tab-meta" id="tabMeta" hidden></div>
                    <div class="editor-container">
                        <textarea class="code-textarea" id="promptEditor" spellcheck="false" placeholder="Loading prompt..."></textarea>
                    </div>
                </div>
            </div>

            <div class="editor-statusbar">
                <span>Tab indent supported (2 spaces) • Hot-reload ready</span>
                <span id="editorInfo">Editing prompt section</span>
            </div>
        </div>

        <!-- RIGHT PANE: Live Output Preview -->
        <div class="pane pane-preview">
            <div class="pane-toolbar">
                <div class="char-select-row">
                    <label style="font-size: 12px; color: var(--text-dim);">Character:</label>
                    <select id="charSelect">
                        <option value="">Loading characters...</option>
                    </select>
                    <button class="btn-secondary" id="btnRandomChar" title="Pick random character">🎲 Random</button>

                    <span id="sceneModeWrap" style="display: flex; align-items: center; gap: 6px;">
                        <label for="scenarioSelect" style="font-size: 12px; color: var(--text-dim); margin-left: 6px;">Scenario:</label>
                        <select id="scenarioSelect" style="max-width: 190px;" title="What is happening in the previewed turn. Only arguments to the turn - nothing in the world is changed."></select>
                    </span>
                </div>

                <div style="display: flex; gap: 6px;">
                    <button class="btn-emerald" id="btnTestLLM" title="Test current prompt against local llama-server on :8080">🧪 Test with LLM</button>
                    <button class="btn-secondary" id="btnCopyPrompt" title="Copy full prompt to clipboard">📋 Copy</button>
                    <button class="btn-secondary" id="btnRefreshPreview" title="Refresh prompt preview">↻ Refresh</button>
                </div>
            </div>

            <!-- Character Hero Card -->
            <div class="char-hero" id="charHero">
                <div class="char-info-col">
                    <h2 id="charName">Loading Character...</h2>
                    <div class="char-badges" id="charBadges">
                        <span class="badge badge-noble" id="charRank">Station</span>
                        <span class="badge badge-role" id="charRoles">Roles</span>
                        <span class="badge badge-common" id="charTraits">Traits</span>
                    </div>
                </div>
                <div style="text-align: right; font-size: 11.5px; color: var(--text-dim);" id="charStats">
                    Health: 100 • Stress: 0
                </div>
            </div>

            <!-- Token Metrics Banner -->
            <div class="metrics-banner">
                <div class="metric-pill-group">
                    <div>
                        <strong style="color: var(--text-main);">Tokens (est):</strong>
                        <span id="totalTokens">~0</span> / <span id="budgetTokens">20,216</span>
                        <div class="meter-container">
                            <div class="meter-fill" id="tokenMeter" style="width: 50%;"></div>
                        </div>
                    </div>
                    <div style="color: var(--text-faint);">
                        KV-Prefix: <span id="sysTokens" style="color: var(--sky);">~0</span> • Volatile: <span id="userTokens" style="color: var(--gold-main);">~0</span>
                    </div>
                </div>

                <div style="display: flex; gap: 6px;">
                    <div class="tab-bar">
                        <button class="tab-btn active" data-view="full">Full Prompt</button>
                        <button class="tab-btn" data-view="system">System (KV)</button>
                        <button class="tab-btn" data-view="user">User (Volatile)</button>
                    </div>
                </div>
            </div>

            <!-- Preview Content -->
            <div class="preview-content" id="previewDisplay">Generating live preview...</div>
        </div>

        <!-- COMMENTS PANE: notes for Claude, anchored to quoted text -->
        <aside class="pane pane-comments" id="commentsPane" hidden>
            <div class="pane-toolbar comments-toolbar">
                <h3>Comments</h3>
                <div style="display: flex; gap: 6px; align-items: center; flex-wrap: wrap;">
                    <select id="commentScope" title="Which comments to list">
                        <option value="system">This system</option>
                        <option value="all">All systems</option>
                    </select>
                    <select id="commentStatus" title="Open or resolved">
                        <option value="open">Open</option>
                        <option value="resolved">Resolved</option>
                        <option value="any">Both</option>
                    </select>
                    <button class="btn-secondary" id="btnNewNote" title="A comment on the whole prompt, not on a passage">＋ Note</button>
                    <button class="btn-secondary" id="btnCloseComments" title="Hide comments">✕</button>
                </div>
            </div>
            <div class="comments-list" id="commentsList"></div>
            <div class="comments-foot" id="commentsFoot">Select text in the preview or the editor, then press 💬 Comment.</div>
        </aside>

    </div>

    <button id="commentFab" type="button">💬 Comment</button>

    <!-- Test LLM Modal -->
    <div class="modal-overlay" id="llmModal">
        <div class="modal-card">
            <div class="modal-header">
                <h3>🧪 Local LLM Generation Result (:8080)</h3>
                <button class="btn-secondary" id="btnCloseModal">✕ Close</button>
            </div>
            <div class="modal-body" id="llmModalContent">
                Sending prompt to local llama-server...
            </div>
            <div class="modal-footer">
                <span id="llmMeta">Target: http://127.0.0.1:8080 • Model: default</span>
                <button class="btn-gold" id="btnModalCopy">📋 Copy Output</button>
            </div>
        </div>
    </div>

    <!-- Notification Toast -->
    <div id="toast">
        <span id="toastIcon">✓</span>
        <span id="toastMsg">Action completed</span>
    </div>

    <script>
        // State
        let systems = [];
        let currentSystemId = 'dialogue';
        let currentSystem = null;
        let systemConfigs = {};   // systemId -> config
        let systemDrafts = {};    // systemId -> draft
        let activeTab = null;
        let activeView = 'full';
        let characters = [];
        let selectedCharId = null;
        let isFormal = false;
        let scenarios = [];
        let currentScenario = 'standard';
        let sectionQuery = '';
        let lastHighlightTab = null;
        let isDirty = false;
        let previewData = null;
        let previewTimer = null;

        const systemSelect = document.getElementById('systemSelect');
        const editorTabBar = document.getElementById('editorTabBar');
        const editor = document.getElementById('promptEditor');
        const previewDisplay = document.getElementById('previewDisplay');
        const charSelect = document.getElementById('charSelect');
        const statusDot = document.getElementById('statusDot');
        const statusText = document.getElementById('statusText');
        const btnSave = document.getElementById('btnSave');
        const btnRevert = document.getElementById('btnRevert');
        const btnTestLLM = document.getElementById('btnTestLLM');
        const llmModal = document.getElementById('llmModal');
        const llmModalContent = document.getElementById('llmModalContent');
        const llmMeta = document.getElementById('llmMeta');
        const btnCloseModal = document.getElementById('btnCloseModal');
        const btnModalCopy = document.getElementById('btnModalCopy');

        // Toast
        function showToast(msg, isSuccess = true) {
            const toast = document.getElementById('toast');
            document.getElementById('toastMsg').innerText = msg;
            document.getElementById('toastIcon').innerText = isSuccess ? '✓' : '⚠';
            toast.style.borderColor = isSuccess ? 'var(--gold-main)' : 'var(--crimson)';
            toast.classList.add('visible');
            setTimeout(() => toast.classList.remove('visible'), 3200);
        }

        // Mark dirty
        function setDirty(dirty) {
            isDirty = dirty;
            if (dirty) {
                statusDot.classList.add('dirty');
                statusText.innerText = 'Unsaved Edits in Draft';
                btnSave.style.boxShadow = '0 0 14px var(--gold-glow)';
            } else {
                statusDot.classList.remove('dirty');
                statusText.innerText = 'Saved to Game Code';
                btnSave.style.boxShadow = 'none';
            }
        }

        // Init
        async function init() {
            try {
                const [sysRes, charRes] = await Promise.all([
                    fetch('/api/prompt-editor/systems').then(r => r.json()),
                    fetch('/api/prompt-editor/characters').then(r => r.json())
                ]);

                systems = sysRes.systems || [];
                scenarios = sysRes.scenarios || [];
                const scenarioSelect = document.getElementById('scenarioSelect');
                scenarioSelect.innerHTML = '';
                scenarios.forEach(sc => {
                    const opt = document.createElement('option');
                    opt.value = sc.id;
                    opt.innerText = sc.name;
                    scenarioSelect.appendChild(opt);
                });
                scenarioSelect.value = currentScenario;
                characters = charRes.characters || [];

                // Group systems by category
                const categories = {};
                systems.forEach(s => {
                    const cat = s.category || 'Other';
                    if (!categories[cat]) categories[cat] = [];
                    categories[cat].push(s);
                });

                systemSelect.innerHTML = '';
                for (const [catName, catSystems] of Object.entries(categories)) {
                    const optgroup = document.createElement('optgroup');
                    optgroup.label = catName;
                    catSystems.forEach(s => {
                        const opt = document.createElement('option');
                        opt.value = s.id;
                        let badge = '';
                        if (s.status === 'retired') badge = ' [Retired]';
                        else if (s.status === 'partial') badge = ' [Partial/NPCs]';
                        opt.innerText = `${s.icon} ${s.name}${badge}`;
                        optgroup.appendChild(opt);
                    });
                    systemSelect.appendChild(optgroup);
                }

                // Check URL query param for ?system=
                const urlParams = new URLSearchParams(window.location.search);
                const querySystem = urlParams.get('system');
                if (querySystem && systems.some(s => s.id === querySystem)) {
                    currentSystemId = querySystem;
                }
                systemSelect.value = currentSystemId;

                // Populate characters
                charSelect.innerHTML = '';
                characters.forEach(c => {
                    const opt = document.createElement('option');
                    opt.value = c.id;
                    opt.innerText = `${c.name} (${c.category}${c.roles.length ? ' • ' + c.roles.join(', ') : ''})`;
                    charSelect.appendChild(opt);
                });

                if (characters.length > 0) {
                    selectedCharId = characters[0].id;
                    charSelect.value = selectedCharId;
                }

                // Load initial system
                await loadSystem(currentSystemId);
            } catch (err) {
                console.error(err);
                previewDisplay.innerText = 'Error initializing workbench: ' + err.message;
            }
        }

        // Switch Prompt System
        async function loadSystem(systemId) {
            if (activeTab && systemDrafts[currentSystemId] && !editor.readOnly) {
                systemDrafts[currentSystemId][activeTab] = editor.value;
            }
            activeTab = null;
            lastHighlightTab = null;
            currentSystemId = systemId;
            currentSystem = systems.find(s => s.id === systemId);
            if (!currentSystem) return;

            let statusSuffix = '';
            if (currentSystem.status === 'retired') {
                statusSuffix = ' • ⚠️ Retired / Legacy Prototype';
            } else if (currentSystem.status === 'partial') {
                statusSuffix = ' • ℹ️ Partial (NPCs & Background Only)';
            }
            document.getElementById('workbenchSubhead').innerText = `${currentSystem.icon} ${currentSystem.name}${statusSuffix}`;

            // Show/hide Scene mode select if dialogue
            document.getElementById('sceneModeWrap').style.display = (systemId === 'dialogue') ? 'flex' : 'none';

            // Fetch config if not cached
            if (!systemConfigs[systemId]) {
                const cfg = await fetch(`/api/prompt-editor/config?system=${encodeURIComponent(systemId)}`).then(r => r.json());
                systemConfigs[systemId] = cfg;
                systemDrafts[systemId] = JSON.parse(JSON.stringify(cfg));
            }

            renderTabs();
            setDirty(checkSystemDirty(systemId));
            triggerPreview();
        }

        function checkSystemDirty(systemId) {
            const cfg = systemConfigs[systemId] || {};
            const dft = systemDrafts[systemId] || {};
            return Object.keys(cfg).some(k => cfg[k] !== dft[k]);
        }

        // Render Dynamic Tabs for Left Pane
        function isGrouped() {
            return (currentSystem.tabs || []).some(t => t.group);
        }

        function isTabEdited(tabId) {
            const cfg = systemConfigs[currentSystemId] || {};
            const dft = systemDrafts[currentSystemId] || {};
            return cfg[tabId] !== dft[tabId];
        }

        // The grouped list (the dialogue prompt's ~100 sections): groups in prompt
        // order, a filter over names, conditions and text, a dot on edited ones.
        function renderSectionList() {
            const list = document.getElementById('sectionList');
            list.innerHTML = '';
            const draft = systemDrafts[currentSystemId] || {};
            const q = sectionQuery;
            const groups = [];
            const byName = {};
            (currentSystem.tabs || []).forEach(t => {
                if (q) {
                    const hay = (t.name + ' ' + (t.when || '') + ' ' + (t.desc || '') + ' ' + (draft[t.id] || '')).toLowerCase();
                    if (!hay.includes(q)) return;
                }
                const g = t.group || 'Other';
                if (!byName[g]) { byName[g] = []; groups.push(g); }
                byName[g].push(t);
            });
            if (!groups.length) {
                const empty = document.createElement('div');
                empty.className = 'section-empty';
                empty.innerText = 'No section matches.';
                list.appendChild(empty);
                return;
            }
            groups.forEach(g => {
                const det = document.createElement('details');
                det.className = 'section-group';
                const holdsActive = byName[g].some(t => t.id === activeTab);
                det.open = !!q || holdsActive || groups.length <= 3 || g === groups[0];
                const sum = document.createElement('summary');
                const label = document.createElement('span');
                label.innerText = g;
                const count = document.createElement('span');
                count.className = 'count';
                count.innerText = byName[g].length;
                sum.appendChild(label);
                sum.appendChild(count);
                det.appendChild(sum);
                byName[g].forEach(t => {
                    const b = document.createElement('button');
                    b.type = 'button';
                    b.className = 'section-item'
                        + (t.id === activeTab ? ' active' : '')
                        + (t.readonly ? ' ro' : '')
                        + (isTabEdited(t.id) ? ' edited' : '');
                    b.dataset.tab = t.id;
                    b.innerText = t.name;
                    b.title = t.when ? `Appears ${t.when}` : (t.desc || '');
                    b.addEventListener('click', () => switchTab(t.id));
                    det.appendChild(b);
                });
                list.appendChild(det);
            });
        }

        function renderTabs() {
            editorTabBar.innerHTML = '';
            const tabs = currentSystem.tabs || [];
            const nav = document.getElementById('sectionNav');
            if (!tabs.length) { nav.hidden = true; return; }

            if (isGrouped()) {
                nav.hidden = false;
                const lab = document.createElement('div');
                lab.className = 'active-section-label';
                lab.id = 'activeSectionLabel';
                editorTabBar.appendChild(lab);
                activeTab = null;
                switchTab(tabs[0].id);
                return;
            }
            nav.hidden = true;
            activeTab = null;

            tabs.forEach((t, idx) => {
                const btn = document.createElement('button');
                btn.className = 'tab-btn' + (idx === 0 ? ' active' : '');
                btn.dataset.tab = t.id;
                btn.innerText = t.name;
                btn.title = t.desc || '';
                btn.addEventListener('click', () => switchTab(t.id));
                editorTabBar.appendChild(btn);
            });

            // Activate first tab
            switchTab(tabs[0].id);
        }

        // Switch active tab within current system
        function switchTab(tabId) {
            const draft = systemDrafts[currentSystemId];
            if (activeTab && draft && activeTab !== tabId) {
                draft[activeTab] = editor.value;
            }

            activeTab = tabId;
            editorTabBar.querySelectorAll('.tab-btn').forEach(btn => {
                btn.classList.toggle('active', btn.dataset.tab === tabId);
            });

            const tabDef = (currentSystem.tabs || []).find(t => t.id === tabId) || { name: tabId, desc: '' };
            editor.readOnly = !!tabDef.readonly;
            if (tabDef.readonly) {
                document.getElementById('tabDescription').innerText = `${tabDef.desc || ''} • READ-ONLY: ${tabDef.note || 'cannot be saved here.'}`;
            } else if (currentSystem.status_note && !isGrouped()) {
                document.getElementById('tabDescription').innerHTML = `<span>${tabDef.desc || ''}</span> • <span style="color: var(--gold-main); font-style: italic;">${currentSystem.status_note}</span>`;
            } else {
                document.getElementById('tabDescription').innerText = tabDef.desc || '';
            }
            const tabFile = (tabDef.module && tabDef.group && tabDef.group.indexOf('Static') !== 0)
                ? 'backend/' + tabDef.module.replace(/\./g, '/') + '.py'
                : currentSystem.target_file;
            document.getElementById('editorInfo').innerText = `Editing: ${tabDef.name} (${tabFile})`;

            editor.value = (draft && draft[tabId] !== undefined) ? draft[tabId] : '';
            updateCharCount();

            if (isGrouped()) {
                const lab = document.getElementById('activeSectionLabel');
                if (lab) {
                    lab.innerHTML = '';
                    const g = document.createElement('span');
                    g.innerText = (tabDef.group || '') + ' / ';
                    const b = document.createElement('b');
                    b.innerText = tabDef.name;
                    lab.appendChild(g);
                    lab.appendChild(b);
                }
                renderSectionList();
            }
            renderTabMeta(tabDef);
            renderPreview();
        }

        // When the text appears, and the slots the game fills (click to insert one).
        function renderTabMeta(tabDef) {
            const meta = document.getElementById('tabMeta');
            meta.innerHTML = '';
            const slots = tabDef.slots || [];
            if (!tabDef.when && !slots.length) { meta.hidden = true; return; }
            meta.hidden = false;
            if (tabDef.when) {
                const w = document.createElement('span');
                w.className = 'when';
                w.append('Appears ');
                const b = document.createElement('b');
                b.innerText = tabDef.when;
                w.appendChild(b);
                meta.appendChild(w);
            }
            if (slots.length) {
                const lab = document.createElement('span');
                lab.innerText = (tabDef.when ? ' • ' : '') + 'Slots the game fills:';
                meta.appendChild(lab);
                slots.forEach(sl => {
                    const chip = document.createElement('button');
                    chip.type = 'button';
                    chip.className = 'slot-chip';
                    chip.innerText = '{' + sl + '}';
                    chip.title = 'Insert at the cursor. Every slot must stay in the text.';
                    chip.addEventListener('click', () => {
                        if (editor.readOnly) return;
                        const tok = '{' + sl + '}';
                        const a = editor.selectionStart, z = editor.selectionEnd;
                        editor.value = editor.value.slice(0, a) + tok + editor.value.slice(z);
                        editor.selectionStart = editor.selectionEnd = a + tok.length;
                        editor.focus();
                        onEditorInput();
                    });
                    meta.appendChild(chip);
                });
            }
        }

        function updateCharCount() {
            const count = editor.value.length;
            document.getElementById('charCount').innerText = `${count.toLocaleString()} chars (~${Math.round(count / 4)} tokens)`;
        }

        // Editor input
        function onEditorInput() {
            const draft = systemDrafts[currentSystemId];
            if (draft && activeTab) {
                draft[activeTab] = editor.value;
            }
            updateCharCount();
            setDirty(checkSystemDirty(currentSystemId));
            if (isGrouped()) {
                const item = document.querySelector(`.section-item[data-tab="${CSS.escape(activeTab)}"]`);
                if (item) item.classList.toggle('edited', isTabEdited(activeTab));
            }

            clearTimeout(previewTimer);
            previewTimer = setTimeout(triggerPreview, 350);
        }

        editor.addEventListener('input', onEditorInput);

        // Tab key indent
        editor.addEventListener('keydown', function(e) {
            if (e.key === 'Tab') {
                e.preventDefault();
                const start = this.selectionStart;
                const end = this.selectionEnd;
                this.value = this.value.substring(0, start) + '  ' + this.value.substring(end);
                this.selectionStart = this.selectionEnd = start + 2;
                onEditorInput();
            }
        });

        // System select change
        systemSelect.addEventListener('change', () => {
            loadSystem(systemSelect.value);
        });

        // View toggle (Full / System / User)
        document.querySelectorAll('.tab-btn[data-view]').forEach(btn => {
            btn.addEventListener('click', () => {
                document.querySelectorAll('.tab-btn[data-view]').forEach(b => b.classList.remove('active'));
                btn.classList.add('active');
                activeView = btn.dataset.view;
                renderPreview();
            });
        });

        // Character selection
        charSelect.addEventListener('change', () => {
            selectedCharId = charSelect.value;
            triggerPreview();
        });

        // Scene mode selection
        document.getElementById('scenarioSelect').addEventListener('change', (e) => {
            currentScenario = e.target.value;
            isFormal = currentScenario === 'council';
            triggerPreview();
        });

        document.getElementById('sectionSearch').addEventListener('input', (e) => {
            sectionQuery = e.target.value.trim().toLowerCase();
            renderSectionList();
        });

        // Random character
        document.getElementById('btnRandomChar').addEventListener('click', () => {
            if (!characters.length) return;
            const r = characters[Math.floor(Math.random() * characters.length)];
            selectedCharId = r.id;
            charSelect.value = selectedCharId;
            triggerPreview();
        });

        // Refresh preview button
        document.getElementById('btnRefreshPreview').addEventListener('click', triggerPreview);

        // Copy button
        document.getElementById('btnCopyPrompt').addEventListener('click', () => {
            if (!previewData) return;
            let textToCopy = previewData.full_prompt;
            if (activeView === 'system') textToCopy = previewData.system_prompt;
            if (activeView === 'user') textToCopy = previewData.user_prompt;

            navigator.clipboard.writeText(textToCopy).then(() => {
                showToast('Prompt copied to clipboard!');
            });
        });

        // Revert button
        btnRevert.addEventListener('click', () => {
            if (!confirm(`Revert all edits for ${currentSystem.name} back to code on disk?`)) return;
            systemDrafts[currentSystemId] = JSON.parse(JSON.stringify(systemConfigs[currentSystemId]));
            switchTab(activeTab);
            setDirty(false);
            triggerPreview();
            showToast(`Reverted ${currentSystem.name} to code state`);
        });

        // Save button
        btnSave.addEventListener('click', async () => {
            clearTimeout(previewTimer);
            const draft = systemDrafts[currentSystemId];
            if (activeTab && draft) {
                draft[activeTab] = editor.value;
            }

            btnSave.disabled = true;
            btnSave.innerText = 'Saving...';

            const payload = {
                system: currentSystemId,
                fields: draft
            };

            try {
                const res = await fetch('/api/prompt-editor/save', {
                    method: 'POST',
                    headers: { 'Content-Type': 'application/json' },
                    body: JSON.stringify(payload)
                });
                const data = await res.json();
                if (!res.ok) throw new Error(data.detail || 'Save failed');

                await refreshConfigsAfterSave();
                setDirty(checkSystemDirty(currentSystemId));
                showToast(data.message || 'Saved to game code and the running game.');
                if (activeTab) {
                    const cur = (currentSystem.tabs || []).find(t => t.id === activeTab);
                    if (cur) { editor.value = systemDrafts[currentSystemId][activeTab]; updateCharCount(); }
                }
                if (isGrouped()) renderSectionList();
                triggerPreview();
            } catch (err) {
                console.error(err);
                alert('Save error: ' + err.message);
            } finally {
                btnSave.disabled = false;
                btnSave.innerText = '💾 Save to Game Code';
            }
        });

        async function refreshConfigsAfterSave() {
            for (const sid of Object.keys(systemConfigs)) {
                let fresh;
                try {
                    fresh = await fetch(`/api/prompt-editor/config?system=${encodeURIComponent(sid)}`).then(r => r.json());
                } catch (e) { continue; }
                const oldCfg = systemConfigs[sid] || {};
                const dft = systemDrafts[sid] || {};
                const isCur = sid === currentSystemId;
                for (const k of Object.keys(fresh)) {
                    // the current system was just saved: its drafts ARE the saved text;
                    // elsewhere a tab with unsaved edits keeps them
                    if (isCur || dft[k] === undefined || dft[k] === oldCfg[k]) dft[k] = fresh[k];
                }
                systemConfigs[sid] = fresh;
                systemDrafts[sid] = dft;
            }
        }

        // Test with LLM Button
        btnTestLLM.addEventListener('click', async () => {
            if (!previewData) return;

            llmModal.classList.add('active');
            llmModalContent.innerText = '⏳ Sending prompt to local llama-server on http://127.0.0.1:8080...\nWaiting for LLM completion...';
            llmMeta.innerText = `Target: :8080 • System: ${currentSystem.name} • JSON Mode: ${previewData.json_mode ? 'Yes' : 'No'}`;

            try {
                const res = await fetch('/api/prompt-editor/test-llm', {
                    method: 'POST',
                    headers: { 'Content-Type': 'application/json' },
                    body: JSON.stringify({
                        system_prompt: previewData.system_prompt,
                        user_prompt: previewData.user_prompt,
                        max_tokens: 600,
                        temperature: 0.7,
                        json_mode: previewData.json_mode !== false
                    })
                });
                const data = await res.json();
                if (data.online) {
                    let formatted = data.raw;
                    try {
                        const parsed = JSON.parse(data.raw);
                        formatted = JSON.stringify(parsed, null, 2);
                    } catch (e) {}
                    llmModalContent.innerText = formatted;
                    llmMeta.innerText = `Online (:8080) • Latency: ${data.latency_ms}ms • Completion Tokens: ${data.usage?.completion_tokens || 'N/A'}`;
                } else {
                    llmModalContent.innerHTML = `<span style="color: var(--gold-main); font-weight: 600;">⚠ Local llama-server was not reachable:</span>\n\n${data.error}\n\nTip: You can start the game or run llama-server on port 8080 to test live responses with the 1066 model.`;
                    llmMeta.innerText = `Offline (:8080) • Error`;
                }
            } catch (err) {
                llmModalContent.innerText = 'Error calling test endpoint: ' + err.message;
            }
        });

        btnCloseModal.addEventListener('click', () => {
            llmModal.classList.remove('active');
        });

        btnModalCopy.addEventListener('click', () => {
            navigator.clipboard.writeText(llmModalContent.innerText).then(() => {
                showToast('LLM response copied to clipboard!');
            });
        });

        // Trigger Preview Generation
        async function triggerPreview() {
            previewDisplay.style.opacity = '0.5';

            const draft = systemDrafts[currentSystemId] || {};
            const payload = {
                system: currentSystemId,
                character_id: selectedCharId,
                is_formal: isFormal,
                fields: draft,
                options: { scenario: currentScenario },
            };

            try {
                const res = await fetch('/api/prompt-editor/preview', {
                    method: 'POST',
                    headers: { 'Content-Type': 'application/json' },
                    body: JSON.stringify(payload)
                });
                const data = await res.json();
                if (!res.ok) throw new Error(data.detail || 'Preview generation failed');

                previewData = data;
                renderPreview();
                renderCharCard(data.character);
                renderMetrics(data.metrics);
            } catch (err) {
                console.error(err);
                previewDisplay.innerText = 'Error generating prompt: ' + err.message;
            } finally {
                previewDisplay.style.opacity = '1';
            }
        }

        function renderCharCard(c) {
            if (!c) return;
            document.getElementById('charName').innerText = c.name;
            document.getElementById('charRank').innerText = c.is_noble ? '👑 Noble' : 'Commoner';
            document.getElementById('charRank').className = c.is_noble ? 'badge badge-noble' : 'badge badge-common';
            
            const rolesText = (c.roles && c.roles.length) ? c.roles.join(', ') : 'No special title';
            document.getElementById('charRoles').innerText = rolesText;

            const traitsText = (c.traits && c.traits.length) ? c.traits.slice(0, 3).join(', ') : 'Calm';
            document.getElementById('charTraits').innerText = traitsText;

            document.getElementById('charStats').innerText = `Health: ${c.health || 100} • Stress: ${c.stress || 0}`;
        }

        function renderMetrics(m) {
            if (!m) return;
            document.getElementById('totalTokens').innerText = `~${m.total_tokens.toLocaleString()}`;
            document.getElementById('budgetTokens').innerText = `${m.budget.toLocaleString()} (${m.budget_percent}%)`;
            document.getElementById('sysTokens').innerText = `~${m.system_tokens.toLocaleString()}`;
            document.getElementById('userTokens').innerText = `~${m.user_tokens.toLocaleString()}`;

            const meter = document.getElementById('tokenMeter');
            meter.style.width = Math.min(100, m.budget_percent) + '%';
            meter.className = 'meter-fill' + (m.budget_percent > 85 ? ' danger' : (m.budget_percent > 65 ? ' warning' : ''));
        }

        // The longest stretch of the active tab's text that no slot interrupts:
        // that is what can be found, verbatim, in the filled prompt.
        function findableFragment(text) {
            const parts = (text || '').split(/\{[A-Za-z_][A-Za-z0-9_]*\}/)
                .map(p => p.trim()).filter(p => p.length >= 8);
            if (!parts.length) return '';
            return parts.reduce((a, b) => (b.length > a.length ? b : a)).slice(0, 400);
        }

        function renderPreview() {
            if (!previewData) return;
            let text;
            if (activeView === 'system') text = previewData.system_prompt;
            else if (activeView === 'user') text = previewData.user_prompt;
            else text = previewData.full_prompt;
            text = text || '';

            previewDisplay.innerHTML = '';
            const tabDef = (currentSystem && (currentSystem.tabs || []).find(t => t.id === activeTab)) || null;
            const draft = systemDrafts[currentSystemId] || {};
            const frag = tabDef ? findableFragment(draft[activeTab]) : '';
            const at = frag ? text.indexOf(frag) : -1;

            if (tabDef && frag && at < 0) {
                const note = document.createElement('div');
                note.className = 'preview-notice';
                const inFull = (previewData.full_prompt || '').indexOf(frag) >= 0;
                note.innerText = inFull
                    ? `"${tabDef.name}" is in the other half of the prompt - switch to Full to see it.`
                    : tabDef.when
                    ? `"${tabDef.name}" is not in this preview. It appears ${tabDef.when}. `
                      + 'Try another character or scenario; a section that needs something under way '
                      + 'in the world (a hold, a follow, a seat) shows only in a real turn.'
                    : `"${tabDef.name}" is not part of this system's sample preview - the preview shows `
                      + 'one call, and this text is used by another. Your edit still saves and reaches the game.';
                previewDisplay.appendChild(note);
            }
            // The prompt text sits in its own box, so a selection's offsets count
            // from the prompt's first character and never from the notice above.
            const ranges = [];
            if (at >= 0) ranges.push({ a: at, z: at + frag.length, sec: true });
            commentRangesIn(text).forEach(r => ranges.push(r));
            const body = document.createElement('div');
            body.id = 'previewText';
            renderRanges(body, text, ranges);
            previewDisplay.appendChild(body);
            if (at >= 0 && lastHighlightTab !== activeTab) {
                const first = body.querySelector('.sec');
                if (first) first.scrollIntoView({ block: 'center' });
                lastHighlightTab = activeTab;
            }
            // (not while a comment or reply is being typed: a preview refresh
            // must not take the cursor out of it)
            if (!commentsPane.hidden && !(commentsPane.contains(document.activeElement)
                    && document.activeElement.tagName === 'TEXTAREA')) renderComments();
        }

        // Paint text with overlapping ranges: the active section (gold) and the
        // passages comments were made on (blue, click to open the comment).
        function renderRanges(box, text, ranges) {
            if (!ranges.length) { box.appendChild(document.createTextNode(text)); return; }
            const cuts = new Set([0, text.length]);
            ranges.forEach(r => { cuts.add(r.a); cuts.add(r.z); });
            const pts = [...cuts].sort((x, y) => x - y);
            for (let i = 0; i + 1 < pts.length; i++) {
                const p = pts[i], q = pts[i + 1];
                if (q <= p) continue;
                const over = ranges.filter(r => r.a <= p && r.z >= q);
                const seg = text.slice(p, q);
                if (!over.length) { box.appendChild(document.createTextNode(seg)); continue; }
                const span = document.createElement('span');
                const ids = over.filter(r => r.cid).map(r => r.cid);
                span.className = (ids.length ? 'cmt' : '') + (over.some(r => r.sec) ? ' sec' : '');
                if (ids.length) {
                    span.dataset.cids = ids.join(' ');
                    span.title = 'Comment - click to open';
                    span.addEventListener('click', () => {
                        const s = window.getSelection();
                        if (s && !s.isCollapsed) return;   // a drag to select is not a click
                        openPane();
                        flashCard(ids[ids.length - 1]);
                    });
                }
                span.textContent = seg;
                box.appendChild(span);
            }
        }

        // ================= COMMENTS (for Claude) =================
        // Store: bugs/prompt_comments.json, through /api/prompt-editor/comments.
        // A comment holds the QUOTE it was made on plus a little context either
        // side, and is found again by that text: the preview changes with every
        // edit, character and scenario, so offsets would not survive.
        let comments = [];
        let commentsSig = '';
        let composer = null;          // the anchor of a comment being written
        let composerText = '';
        let fabAnchor = null;
        const replyOpen = new Set();
        const replyDrafts = {};
        const commentsPane = document.getElementById('commentsPane');
        const commentsList = document.getElementById('commentsList');
        const commentFab = document.getElementById('commentFab');
        const CONTEXT = 80;
        const VIEW_LABEL = { full: 'Full prompt', system: 'System (KV)', user: 'User (Volatile)', editor: 'Editor' };

        function viewText(view) {
            if (!previewData) return '';
            if (view === 'system') return previewData.system_prompt || '';
            if (view === 'user') return previewData.user_prompt || '';
            return previewData.full_prompt || '';
        }

        // Where a comment's quote stands in this text: the occurrence whose
        // context matches best, or -1.
        function locateQuote(text, c) {
            const q = c.quote || '';
            if (!q || !text) return -1;
            let best = -1, bestScore = -1, from = 0;
            for (let n = 0; n < 200; n++) {
                const i = text.indexOf(q, from);
                if (i < 0) break;
                let score = 0;
                const b = c.before || '', a = c.after || '';
                if (b) score += commonSuffix(text.slice(Math.max(0, i - b.length), i), b);
                if (a) score += commonPrefix(text.slice(i + q.length, i + q.length + a.length), a);
                if (score > bestScore) { best = i; bestScore = score; }
                from = i + 1;
            }
            return best;
        }
        function commonSuffix(x, y) { let n = 0; while (n < x.length && n < y.length && x[x.length - 1 - n] === y[y.length - 1 - n]) n++; return n; }
        function commonPrefix(x, y) { let n = 0; while (n < x.length && n < y.length && x[n] === y[n]) n++; return n; }

        function commentRangesIn(text) {
            const out = [];
            comments.forEach(c => {
                if (c.system !== currentSystemId || c.status !== 'open' || !c.quote) return;
                const i = locateQuote(text, c);
                if (i >= 0) out.push({ a: i, z: i + c.quote.length, cid: c.id });
            });
            return out;
        }

        // The editor section a quote from the filled prompt came from: the one
        // holding it whole, else the one holding its longest line (a slot the
        // game filled breaks the whole quote, not every line of it).
        function findTabForQuote(q) {
            const tabs = (currentSystem && currentSystem.tabs) || [];
            const draft = systemDrafts[currentSystemId] || {};
            if (q.trim().length >= 6) {
                for (const t of tabs) if ((draft[t.id] || '').includes(q)) return t;
            }
            const pieces = q.split('\n').map(s => s.trim()).filter(s => s.length >= 16)
                .sort((x, y) => y.length - x.length).slice(0, 4);
            for (const p of pieces) for (const t of tabs) if ((draft[t.id] || '').includes(p)) return t;
            return null;
        }

        function baseAnchor() {
            return {
                system: currentSystemId,
                character_id: selectedCharId || null,
                character_name: (previewData && previewData.character && previewData.character.name) || null,
                scenario: currentSystemId === 'dialogue' ? currentScenario : null,
            };
        }

        function previewSelectionAnchor() {
            const sel = window.getSelection();
            if (!sel || !sel.rangeCount || sel.isCollapsed) return null;
            const body = document.getElementById('previewText');
            if (!body) return null;
            const r = sel.getRangeAt(0);
            if (!body.contains(r.startContainer) || !body.contains(r.endContainer)) return null;
            const pre = document.createRange();
            pre.selectNodeContents(body);
            pre.setEnd(r.startContainer, r.startOffset);
            const text = viewText(activeView);
            const a = pre.toString().length;
            const z = a + r.toString().length;
            const quote = text.slice(a, z);
            if (!quote.trim()) return null;
            const t = findTabForQuote(quote);
            return Object.assign(baseAnchor(), {
                view: activeView, quote,
                before: text.slice(Math.max(0, a - CONTEXT), a),
                after: text.slice(z, z + CONTEXT),
                tab: t ? t.id : null, tab_name: t ? t.name : null,
            });
        }

        function editorSelectionAnchor() {
            const a = editor.selectionStart, z = editor.selectionEnd;
            if (z <= a) return null;
            const text = editor.value;
            const quote = text.slice(a, z);
            if (!quote.trim()) return null;
            const t = (currentSystem.tabs || []).find(x => x.id === activeTab);
            return Object.assign(baseAnchor(), {
                view: 'editor', quote,
                before: text.slice(Math.max(0, a - CONTEXT), a),
                after: text.slice(z, z + CONTEXT),
                tab: activeTab, tab_name: t ? t.name : activeTab,
            });
        }

        function showFab(anchor, x, y) {
            fabAnchor = anchor;
            commentFab.classList.add('visible');
            const w = commentFab.offsetWidth || 110, h = commentFab.offsetHeight || 28;
            commentFab.style.left = Math.max(8, Math.min(window.innerWidth - w - 8, x + 10)) + 'px';
            commentFab.style.top = Math.max(8, Math.min(window.innerHeight - h - 8, y + 12)) + 'px';
        }
        function hideFab() { commentFab.classList.remove('visible'); fabAnchor = null; }

        previewDisplay.addEventListener('mouseup', (e) => {
            setTimeout(() => {
                const anc = previewSelectionAnchor();
                if (anc) showFab(anc, e.clientX, e.clientY); else hideFab();
            }, 0);
        });
        editor.addEventListener('mouseup', (e) => {
            setTimeout(() => {
                const anc = editorSelectionAnchor();
                if (anc) showFab(anc, e.clientX, e.clientY); else hideFab();
            }, 0);
        });
        // keep the selection alive while the button is pressed
        commentFab.addEventListener('mousedown', (e) => e.preventDefault());
        commentFab.addEventListener('click', () => {
            if (!fabAnchor) return;
            const anc = fabAnchor;
            hideFab();
            startComposer(anc);
        });
        document.addEventListener('mousedown', (e) => {
            if (e.target !== commentFab) hideFab();
        });
        previewDisplay.addEventListener('scroll', hideFab);
        editor.addEventListener('scroll', hideFab);
        editor.addEventListener('input', hideFab);
        document.addEventListener('keydown', (e) => {
            if (e.key === 'Escape') hideFab();
        });

        function openPane() {
            if (commentsPane.hidden) {
                commentsPane.hidden = false;
                renderComments();
            }
        }
        document.getElementById('btnComments').addEventListener('click', () => {
            if (commentsPane.hidden) openPane(); else commentsPane.hidden = true;
        });
        document.getElementById('btnCloseComments').addEventListener('click', () => { commentsPane.hidden = true; });
        document.getElementById('commentScope').addEventListener('change', renderComments);
        document.getElementById('commentStatus').addEventListener('change', renderComments);
        document.getElementById('btnNewNote').addEventListener('click', () => {
            startComposer(Object.assign(baseAnchor(), {
                view: activeView, quote: '', before: '', after: '', tab: null, tab_name: null,
            }));
        });

        function startComposer(anchor) {
            composer = anchor;
            composerText = '';
            openPane();
            renderComments();
            const box = commentsList.querySelector('.c-composer textarea');
            if (box) { box.focus(); commentsList.scrollTop = 0; }
        }

        async function api(path, method = 'GET', body = null) {
            const res = await fetch(path, {
                method,
                headers: body ? { 'Content-Type': 'application/json' } : {},
                body: body ? JSON.stringify(body) : null,
            });
            const data = await res.json().catch(() => ({}));
            if (!res.ok) throw new Error(data.detail || `HTTP ${res.status}`);
            return data;
        }

        async function loadComments(force = false) {
            let data;
            try { data = await api('/api/prompt-editor/comments'); }
            catch (e) { console.error('comments:', e); return; }
            const sig = JSON.stringify(data.comments || []);
            if (data.store) document.getElementById('commentsFoot').innerText =
                'Saved for Claude in ' + data.store + ' - select text in the preview or the editor to comment on it.';
            if (!force && sig === commentsSig) return;
            // never rebuild under the author's fingers: the next poll will do it
            if (!force && commentsPane.contains(document.activeElement)
                    && document.activeElement.tagName === 'TEXTAREA') return;
            commentsSig = sig;
            comments = data.comments || [];
            updateCommentCount();
            renderPreview();
            if (!commentsPane.hidden) renderComments();
        }
        setInterval(() => { if (document.visibilityState === 'visible') loadComments(); }, 12000);
        document.addEventListener('visibilitychange', () => { if (document.visibilityState === 'visible') loadComments(); });

        function lastAuthor(c) { const t = c.thread || []; return t.length ? t[t.length - 1].author : 'user'; }

        function updateCommentCount() {
            const open = comments.filter(c => c.status === 'open');
            const replied = open.filter(c => lastAuthor(c) === 'claude').length;
            const el = document.getElementById('commentCount');
            el.innerText = open.length;
            el.classList.toggle('has-reply', replied > 0);
            document.getElementById('btnComments').title = `${open.length} open comment(s)`
                + (replied ? `, ${replied} with a reply from Claude` : '')
                + '. Select text in the preview or the editor to comment on it.';
        }

        function el(tag, cls, text) {
            const e = document.createElement(tag);
            if (cls) e.className = cls;
            if (text !== undefined && text !== null) e.textContent = text;
            return e;
        }
        function btn(label, cls, fn, title) {
            const b = el('button', cls || 'btn-secondary', label);
            b.type = 'button';
            if (title) b.title = title;
            b.addEventListener('click', fn);
            return b;
        }

        function systemName(id) {
            const s = systems.find(x => x.id === id);
            return s ? s.name : id;
        }
        function scenarioName(id) {
            const s = scenarios.find(x => x.id === id);
            return s ? s.name : id;
        }

        function metaRow(c) {
            const meta = el('div', 'c-meta');
            if (document.getElementById('commentScope').value === 'all' || c.system !== currentSystemId)
                meta.appendChild(el('span', 'c-tag', systemName(c.system)));
            meta.appendChild(el('span', 'c-tag', c.tab_name || (c.quote ? 'Section unknown' : 'Whole prompt')));
            meta.appendChild(el('span', null, VIEW_LABEL[c.view] || c.view));
            if (c.character_name) meta.appendChild(el('span', null, c.character_name
                + (c.scenario && c.scenario !== 'standard' ? ' · ' + scenarioName(c.scenario) : '')));
            meta.appendChild(el('span', null, (c.created || '').slice(5, 16)));
            if (c.status === 'open') {
                if (lastAuthor(c) === 'claude') meta.appendChild(el('span', 'c-tag reply', 'Claude replied'));
                else meta.appendChild(el('span', 'c-tag waiting', 'Awaiting Claude'));
            } else meta.appendChild(el('span', 'c-tag', 'Resolved'));
            return meta;
        }

        // Is the quote in what is on screen now? (editor: the section's draft)
        function quoteVisible(c) {
            if (!c.quote) return true;
            if (c.system !== currentSystemId) return false;
            if (c.view === 'editor') {
                const d = (systemDrafts[currentSystemId] || {})[c.tab] || '';
                return locateQuote(d, c) >= 0;
            }
            return locateQuote(viewText('full'), c) >= 0;
        }

        function renderComposer() {
            const card = el('div', 'c-card c-composer');
            const meta = el('div', 'c-meta');
            meta.appendChild(el('span', 'c-tag', composer.tab_name || (composer.quote ? 'Section unknown' : 'Whole prompt')));
            meta.appendChild(el('span', null, VIEW_LABEL[composer.view] || composer.view));
            if (composer.character_name) meta.appendChild(el('span', null, composer.character_name));
            card.appendChild(meta);
            card.appendChild(composer.quote
                ? el('div', 'c-quote open', composer.quote)
                : el('div', 'c-quote whole', 'A note on the whole prompt.'));
            const box = el('textarea', 'c-input');
            box.placeholder = 'What would you like to run by Claude?';
            box.value = composerText;
            box.addEventListener('input', () => { composerText = box.value; });
            box.addEventListener('keydown', (e) => {
                if (e.key === 'Enter' && (e.ctrlKey || e.metaKey)) { e.preventDefault(); saveComposer(); }
                if (e.key === 'Escape') { composer = null; renderComments(); }
            });
            card.appendChild(box);
            const acts = el('div', 'c-actions');
            acts.appendChild(btn('Save comment', 'btn-gold', saveComposer));
            acts.appendChild(btn('Cancel', 'btn-secondary', () => { composer = null; renderComments(); }));
            acts.appendChild(el('span', 'c-hint', 'Ctrl+Enter saves'));
            card.appendChild(acts);
            return card;
        }

        async function saveComposer() {
            if (!composer) return;
            const text = composerText.trim();
            if (!text) { showToast('Write something first', false); return; }
            try {
                const c = await api('/api/prompt-editor/comments', 'POST', Object.assign({}, composer, { text }));
                composer = null; composerText = '';
                await loadComments(true);
                flashCard(c.id);
                showToast('Comment saved for Claude');
            } catch (e) { showToast('Comment not saved: ' + e.message, false); }
        }

        function renderCard(c) {
            const card = el('div', 'c-card' + (c.status === 'resolved' ? ' resolved' : ''));
            card.dataset.cid = c.id;
            card.appendChild(metaRow(c));
            if (c.quote) {
                const q = el('div', 'c-quote', c.quote);
                q.title = 'Click to find it in the prompt';
                q.addEventListener('click', () => { q.classList.toggle('open'); goToComment(c); });
                card.appendChild(q);
                if (!quoteVisible(c)) {
                    const miss = el('div', 'c-missing');
                    if (c.system !== currentSystemId) {
                        miss.append('In ' + systemName(c.system) + '. ');
                        miss.appendChild(btn('Open it', '', () => goToComment(c)));
                    } else if (c.view === 'editor') {
                        miss.append('This text is no longer in the section (edited since?).');
                    } else {
                        miss.append('Not in this preview' + (c.character_name ? ` - written while previewing ${c.character_name}` : '')
                            + (c.scenario && c.scenario !== 'standard' ? ` (${scenarioName(c.scenario)})` : '') + ', or edited since. ');
                        if (c.character_id && (c.character_id !== selectedCharId
                                || (c.scenario && c.scenario !== currentScenario)))
                            miss.appendChild(btn('Preview as then', '', () => goToComment(c, true)));
                    }
                    card.appendChild(miss);
                }
            }
            (c.thread || []).forEach(m => {
                const msg = el('div', 'c-msg ' + (m.author === 'claude' ? 'claude' : 'user'));
                const who = el('span', 'who', m.author === 'claude' ? 'Claude' : 'You');
                who.appendChild(el('span', 'at', (m.at || '').slice(5, 16)));
                msg.appendChild(who);
                msg.append(m.text);
                card.appendChild(msg);
            });
            if (replyOpen.has(c.id)) {
                const box = el('textarea', 'c-input');
                box.placeholder = 'Reply...';
                box.value = replyDrafts[c.id] || '';
                box.addEventListener('input', () => { replyDrafts[c.id] = box.value; });
                box.addEventListener('keydown', (e) => {
                    if (e.key === 'Enter' && (e.ctrlKey || e.metaKey)) { e.preventDefault(); sendReply(c.id); }
                });
                card.appendChild(box);
            }
            const acts = el('div', 'c-actions');
            if (replyOpen.has(c.id)) {
                acts.appendChild(btn('Send', 'btn-gold', () => sendReply(c.id)));
                acts.appendChild(btn('Cancel', 'btn-secondary', () => { replyOpen.delete(c.id); renderComments(); }));
            } else {
                acts.appendChild(btn('Reply', 'btn-secondary', () => {
                    replyOpen.add(c.id); renderComments();
                    const b = commentsList.querySelector(`.c-card[data-cid="${c.id}"] textarea`);
                    if (b) b.focus();
                }));
            }
            acts.appendChild(c.status === 'open'
                ? btn('Resolve', 'btn-secondary', () => setCommentStatus(c.id, 'resolved'), 'Done with this one')
                : btn('Reopen', 'btn-secondary', () => setCommentStatus(c.id, 'open')));
            acts.appendChild(btn('Delete', 'btn-secondary danger', () => deleteComment(c.id)));
            card.appendChild(acts);
            return card;
        }

        function renderComments() {
            if (commentsPane.hidden) return;
            const scope = document.getElementById('commentScope').value;
            const status = document.getElementById('commentStatus').value;
            const keepScroll = commentsList.scrollTop;
            commentsList.innerHTML = '';
            if (composer) commentsList.appendChild(renderComposer());
            const shown = comments
                .filter(c => scope === 'all' || c.system === currentSystemId)
                .filter(c => status === 'any' || c.status === status)
                .slice().sort((a, b) => (b.created || '').localeCompare(a.created || ''));
            if (!shown.length && !composer) {
                commentsList.appendChild(el('div', 'comments-empty',
                    status === 'open'
                        ? 'No open comments' + (scope === 'system' ? ' on this system' : '') + '. Select some text in the preview (or the editor) and press 💬 Comment, or add a ＋ Note on the whole prompt. Claude reads them when you ask, and its replies appear here.'
                        : 'Nothing here.'));
            }
            shown.forEach(c => commentsList.appendChild(renderCard(c)));
            commentsList.scrollTop = keepScroll;
        }

        async function sendReply(cid) {
            const text = (replyDrafts[cid] || '').trim();
            if (!text) return;
            try {
                await api(`/api/prompt-editor/comments/${encodeURIComponent(cid)}/reply`, 'POST', { text });
                replyOpen.delete(cid); delete replyDrafts[cid];
                await loadComments(true);
            } catch (e) { showToast('Reply not saved: ' + e.message, false); }
        }
        async function setCommentStatus(cid, status) {
            try {
                await api(`/api/prompt-editor/comments/${encodeURIComponent(cid)}/status`, 'POST', { status });
                await loadComments(true);
            } catch (e) { showToast('Not changed: ' + e.message, false); }
        }
        async function deleteComment(cid) {
            if (!confirm('Delete this comment and its replies?')) return;
            try {
                await api(`/api/prompt-editor/comments/${encodeURIComponent(cid)}`, 'DELETE');
                await loadComments(true);
            } catch (e) { showToast('Not deleted: ' + e.message, false); }
        }

        function flashCard(cid) {
            renderComments();
            const card = commentsList.querySelector(`.c-card[data-cid="${cid}"]`);
            if (!card) return;
            card.scrollIntoView({ block: 'nearest' });
            card.classList.add('flash');
            setTimeout(() => card.classList.remove('flash'), 1600);
        }

        // Take the author to the passage: its system, its section, its view,
        // and (asked) the character and scenario it was written against.
        async function goToComment(c, asThen = false) {
            if (c.system !== currentSystemId) {
                if (!systems.some(s => s.id === c.system)) { showToast('That system is gone', false); return; }
                systemSelect.value = c.system;
                await loadSystem(c.system);
                await triggerPreview();   // loadSystem does not wait for its preview
            }
            if (asThen && c.character_id && characters.some(x => x.id === c.character_id)) {
                selectedCharId = c.character_id;
                charSelect.value = c.character_id;
                if (c.scenario) {
                    currentScenario = c.scenario;
                    isFormal = currentScenario === 'council';
                    document.getElementById('scenarioSelect').value = c.scenario;
                }
                await triggerPreview();
            } else if (asThen) {
                showToast('That character is not in this world any more', false);
            }
            if (c.tab && (currentSystem.tabs || []).some(t => t.id === c.tab) && c.tab !== activeTab) {
                switchTab(c.tab);
            }
            if (c.view === 'editor') {
                const i = locateQuote(editor.value, c);
                if (i < 0) { showToast('That text is no longer in the section', false); return; }
                editor.focus();
                editor.setSelectionRange(i, i + c.quote.length);
                editor.scrollTop = Math.max(0, editor.scrollHeight * (i / Math.max(1, editor.value.length)) - editor.clientHeight / 3);
                return;
            }
            if (c.view !== activeView && ['full', 'system', 'user'].includes(c.view)
                    && locateQuote(viewText(activeView), c) < 0) {
                const b = document.querySelector(`.tab-btn[data-view="${c.view}"]`);
                if (b) b.click();
            }
            const span = [...previewDisplay.querySelectorAll('.cmt')]
                .find(s => (s.dataset.cids || '').split(' ').includes(c.id));
            if (!span) { renderComments(); return; }
            span.scrollIntoView({ block: 'center' });
            const all = [...previewDisplay.querySelectorAll('.cmt')]
                .filter(s => (s.dataset.cids || '').split(' ').includes(c.id));
            all.forEach(s => s.classList.add('focus'));
            setTimeout(() => all.forEach(s => s.classList.remove('focus')), 1600);
        }

        // Initialize on load
        window.addEventListener('DOMContentLoaded', () => { init(); loadComments(true); });
    </script>
</body>
</html>
"""
    return HTMLResponse(content=html)
