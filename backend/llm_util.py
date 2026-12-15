"""Shared llama call-and-parse machinery for the short JSON reaction beats.

The intrusion/witness/field/idle deciders each hand-rolled the same chain:
chat.completions.create → reasoning_content fallback → extract_json_block →
json.loads → empty-check → the caller's canned fallback. chat_json is that
chain, once. PROMPTS stay at the call sites — they differ substantively and
are each scene's voice; only the machinery is shared.
"""
import json
import re
import urllib.parse
import urllib.request

_LOOPBACK_HOSTS = frozenset({"127.0.0.1", "localhost", "::1"})
_NO_PROXY_OPENER = urllib.request.build_opener(urllib.request.ProxyHandler({}))


def is_loopback_url(url):
    """True when `url` targets localhost / 127.0.0.1 / ::1."""
    try:
        host = (urllib.parse.urlparse(str(url or "")).hostname or "").lower()
    except Exception:
        return False
    return host in _LOOPBACK_HOSTS


def local_urllib_open(req_or_url, timeout=2.0):
    """Open a local HTTP URL bypassing HTTP_PROXY / HTTPS_PROXY env vars."""
    return _NO_PROXY_OPENER.open(req_or_url, timeout=timeout)


def local_httpx_client(timeout=None, **kwargs):
    """Return an httpx.Client with trust_env=False so loopback calls bypass proxies."""
    import httpx
    kwargs.setdefault("trust_env", False)
    if timeout is not None:
        kwargs["timeout"] = timeout
    return httpx.Client(**kwargs)


def local_openai_client(base_url="http://127.0.0.1:8080/v1", api_key="not-needed", **kwargs):
    """Return an OpenAI client whose loopback HTTP calls bypass proxy env vars."""
    from openai import OpenAI
    if is_loopback_url(base_url) and "http_client" not in kwargs:
        kwargs["http_client"] = local_httpx_client()
    return OpenAI(base_url=base_url, api_key=api_key, **kwargs)


def extract_json_block(text):
    """Extracts the first valid JSON block from a string, supporting
    reasoning thinking blocks."""
    # 1. Look for ```json ... ``` block
    if "```json" in text:
        parts = text.split("```json")
        if len(parts) >= 2:
            sub = parts[1].split("```")[0].strip()
            return sub

    # 2. Look for general ``` ... ``` block starting with { and ending with }
    if "```" in text:
        parts = text.split("```")
        for part in parts:
            p_strip = part.strip()
            if p_strip.startswith("{") and p_strip.endswith("}"):
                return p_strip

    # 3. Find first '{' and last '}'
    first_brace = text.find("{")
    last_brace = text.rfind("}")
    if first_brace != -1 and last_brace != -1 and last_brace > first_brace:
        return text[first_brace:last_brace + 1].strip()

    return text.strip()


_BEATS = ("their_deed", "outcome", "verdict")


def compose_memory_beats(data):
    """Lift the memory's named fields into the `summary` and `narrative` the
    rest of the engine stores, in place.

    A memory is asked for in named fields rather than one free string, because
    the field NAME is the strongest prime this model has: asked for a
    "summary" it writes a summary — a portrait of what somebody is like — and
    asked for a deed it writes a deed. Measured over a generated world, a
    free-text summary field gave 25.8% spectator openings ("I watched the
    winter frost kill the last of the autumn crops...") against 0/24 from the
    same model on the same souls with the fields named. That lesson is why
    `the_deed` keeps the word "deed" in its name.

    THE SHAPE SINCE LONG MEMORIES 2.0 (2026-09-05): one happening written
    twice. `the_deed` is ONE sentence — the thing done — and becomes the
    `summary` that every prompt in the game reads (dialogue feeds up to thirty
    per soul; the idle brain truncates at 120 characters). `perspective` is
    five sentences of the same happening as the soul tells it to themselves,
    and becomes the `narrative` the dossier and the intro slide read. Neither
    is a join: the fixed order deed-cost-verdict was itself the template the
    player learned to read.

    THE OLD TRIPLE IS STILL ACCEPTED. Saved worlds hold memories written as
    their_deed/outcome/verdict, and the lazy on-demand door may still meet a
    model that answers in that shape; those three are joined with a single
    space into the summary as before and leave `narrative` empty. No
    connective glue: each beat is asked for as a complete sentence, so joining
    them adds no seam, whereas an f-string template ("{when} at {occasion},
    {deed}...") reads like a form letter.

    MUST run BEFORE clean_memory_shapes — that normaliser reads `summary` and
    substitutes a canned string for an empty one, so fields arriving unlifted
    would be silently replaced by "A past recollection." and the whole memory
    lost. Same reason it must run before guard_memories, which screens the
    prose for a faith the dice never dealt.

    `long_term_memories` is the only array asked for since the clean cut of
    2026-09-03: world-gen writes no edge memories and no lord's recollection,
    so there is no second shape to lift.
    """
    raw = data.get("long_term_memories")
    if isinstance(raw, dict):
        raw = [raw]
    if not isinstance(raw, list):
        return data
    for m in raw:
        if not isinstance(m, dict):
            continue
        if not m.get("narrative"):
            persp = str(m.get("perspective") or "").strip()
            if persp:
                m["narrative"] = persp
        if m.get("summary"):
            continue                          # already prose — leave it alone
        deed = str(m.get("the_deed") or "").strip()
        if deed:
            m["summary"] = deed
            continue
        parts = [str(m.get(b, "")).strip() for b in _BEATS]
        joined = " ".join(p for p in parts if p)
        if joined:
            m["summary"] = joined
    return data


def clean_memory_shapes(data):
    """Normalise an enrichment payload's memory arrays in place (and return
    it). Gemma drifts these now and then — bare strings inside the arrays, or
    a lone dict/string for the whole field — and the injection passes call
    .get() on every item long after the bad batch landed (a forge died at 96%
    this way). A stray long-term string still carries prose, so it survives
    as the summary.

    `long_term_memories` is the only array normalised since the clean cut of
    2026-09-03 — nothing asks for edge memories or a lord's recollection any
    more.

    `narrative` is stripped but NEVER defaulted to the summary. An empty
    narrative is stored as NULL and every reader already falls back to the
    summary, so a copy here would only make the dossier print the same
    sentence twice."""
    raw = data.get("long_term_memories")
    if isinstance(raw, (dict, str)):
        raw = [raw]
    if not isinstance(raw, list):
        raw = []
    clean = []
    for m in raw:
        if isinstance(m, str) and m.strip():
            m = {"summary": m.strip()}
        if not isinstance(m, dict):
            continue
        s = m.get("summary")
        m["summary"] = s.strip() if isinstance(s, str) and s.strip() else \
            "A past recollection."
        n = m.get("narrative")
        m["narrative"] = n.strip() if isinstance(n, str) else ""
        imp = m.get("importance")
        if isinstance(imp, str) and imp.strip().isdigit():
            imp = int(imp.strip())
        if not isinstance(imp, int) or isinstance(imp, bool) or not 1 <= imp <= 10:
            imp = 5
        m["importance"] = imp
        clean.append(m)
    data["long_term_memories"] = clean
    return data


_OUTLINE_LINE = re.compile(r"^\s*(?:[*\-•]|\d+[.)])\s", re.M)
_OUTLINE_MARK = re.compile(r"\*\*|^\s*#|\*(?:Revised )?Sentence \d|\*Check:", re.M)


def looks_like_thinking(text):
    """The SECOND leak shape: thinking in the open, `content` NON-EMPTY.

    2026-09-08, world coldfellmark, the page for the lord's sister was 3,411
    chars of the model's own plan — the fact sheet re-listed line by line, the
    prompt's rules as bullets, then `*Sentence 1: Physical presence and role.*`
    with drafts and `*Revised Sentence 4:*` beneath. `content` was full, so
    prose_or_none passed it, and _freeze_spotlight_bodies then froze it into
    the world, where it came back on every boot. The eight clean pages beside
    it were one paragraph each: ZERO line breaks, 340-500 chars.

    The cause is a model told to think and denied the channel
    (thinking_budget_tokens 0 without enable_thinking=false — main.py's
    `--reasoning off` is the cure). This is the belt to that brace: a prose
    page has no parse to fail, so this is its parse. A list marker at the head
    of a line, bold markup, a heading, or a numbered-sentence scaffold is not
    a thing the chronicler is ever asked to write; nor is a page of twelve or
    more line breaks when every prompt says "prose only" (the canned faith
    slide runs four paragraphs with blank lines between — eight breaks — and
    must pass, so six was too tight; the leak had forty-three).
    """
    t = (text or "")
    if not t.strip():
        return False
    return bool(_OUTLINE_LINE.search(t) or _OUTLINE_MARK.search(t)
                or t.count("\n") >= 12)


def prose_or_none(message, where=""):
    """PLAYER-FACING PROSE out of a completion, or None. Never the thinking.

    THE RULE, and it is not negotiable: a prose lane must NEVER fall back to
    `reasoning_content`. A JSON lane may — a leaked thinking trace fails to
    parse and the caller keeps its fallback, so the reasoning channel is a free
    salvage there. Prose has no parse to fail. Whatever comes back is printed to
    the player verbatim.

    What that cost, 2026-09-07 (world fenwickwold, the dense 31B on `ultra`):
    the chronicler's page for the lord and for his court volkhv came out as the
    model's own PLAN — "Role: Chronicler. Perspective: Second person. …No
    headings, no lists, prose only." — a bulleted restatement of the very prompt
    forbidding lists, truncated mid-word where max_tokens cut the thinking off
    before it ever reached `content`. The MoE tiers almost never reason, so this
    slept until someone picked the dense model.

    An empty content means the model spent its budget thinking. That is a
    FAILURE, and the honest answer is None: the caller keeps its grounded
    template, which is a true if plainer page. Returning the thinking is not a
    degraded success, it is a different and much worse bug.
    """
    text = (getattr(message, "content", None) or "").strip()
    if text and looks_like_thinking(text):
        # Content present but SHAPED like a plan, not a page — the 09-08 leak.
        print(f"[llm_util] {where or 'prose'}: content ({len(text)} chars) is an "
              f"outline, not prose — dropping it (thinking in the open; check "
              f"--reasoning off on the llama launch).")
        return None
    if text:
        return text
    thought = (getattr(message, "reasoning_content", None) or "").strip()
    if thought:
        # The one thing worth saying out loud: this is the diagnosable case, and
        # an ABSENT print here means the model was simply silent instead.
        print(f"[llm_util] {where or 'prose'}: model returned {len(thought)} chars "
              f"of reasoning and NO content — dropping it (a thinking trace is "
              f"not prose). Raise max_tokens or check thinking_budget_tokens.")
    return None


def chat_json(client, system, user, *, temperature=0.7, max_tokens=600,
              timeout=25.0, thinking_budget=0):
    """One short JSON completion. Returns the parsed dict, or None on any
    failure or an empty result — the caller keeps its canned fallback.
    Never raises."""
    if client is None:
        return None
    try:
        response = client.chat.completions.create(
            model="default",
            messages=[
                {"role": "system", "content": system},
                {"role": "user", "content": user},
            ],
            response_format={"type": "json_object"},
            temperature=temperature,
            max_tokens=max_tokens,
            timeout=timeout,
            extra_body={"thinking_budget_tokens": thinking_budget},
        )
        raw = response.choices[0].message.content or ""
        reasoning = getattr(
            response.choices[0].message, "reasoning_content", "") or ""
        if not raw.strip() and reasoning:
            raw = reasoning.strip()
        data = json.loads(extract_json_block(raw or "{}"))
        return data if isinstance(data, dict) and data else None
    except Exception as e:
        print(f"[llm_util] chat_json failed: {e}")
        return None
