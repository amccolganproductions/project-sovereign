r"""
Portrait bench — a solo prompt playground for Z-Image-Turbo, wired through the
EXACT graph and avatar-crop the game uses, so what you tune here is what you get
in the dossier.

    .\.venv\Scripts\python.exe portrait_bench.py
    # then open http://127.0.0.1:8199

Type a prompt, pick a seed / steps / CFG, hit Generate. You see BOTH the full
1024x1408 painting AND the 256px avatar circle YuNet cuts from it, so you can
judge framing, not just the face.

⚠ THE GPU. Z-Image wants the whole card. STOP THE GAME BACKEND first (the dialogue
model holds ~22 GB and the two cannot coexist on 32 GB). This bench starts its
own ComfyUI and stops it on Ctrl+C.

Knobs worth turning:
  * CFG  — the adherence dial. It ships at 1.0 (turbo). Try 1.5 / 2.0 / 3.0 to
    see the model follow the words harder — and watch it smear/over-cook past ~3.
  * seed — same prompt, different face. 🎲 rerolls it.
  * steps— 8 is the turbo default; more rarely helps at CFG 1.

Nothing here writes to a world. It's a sketchpad.
"""
import base64
import io
import os
import sys
import time

import httpx
import uvicorn
from fastapi import FastAPI
from fastapi.responses import HTMLResponse, JSONResponse, Response
from PIL import Image
from pydantic import BaseModel

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from db import portrait as P               # noqa: E402
import portrait_engine as PE               # noqa: E402

PORT = 8199
_last = {"full": None, "avatar": None}     # most recent PNGs, in memory


class RawSpec:
    """A stand-in for PromptSpec: graph_zimage only ever calls .to_text()."""
    def __init__(self, text):
        self._t = text

    def to_text(self):
        return self._t


def render(prompt, seed, steps, cfg, negative=""):
    # One model now: Z-Image-Turbo int8 (the shipping weights). ERNIE and the full
    # base are gone.
    graph, save = P.graph_zimage(RawSpec(prompt), int(seed), steps=int(steps),
                                 cfg=float(cfg), negative=negative)
    r = httpx.post(f"{PE.COMFY_URL}/prompt", json={"prompt": graph}, timeout=30.0)
    if r.status_code != 200:
        raise RuntimeError(f"/prompt {r.status_code}: {r.text[:400]}")
    pid = r.json()["prompt_id"]
    deadline = time.time() + 300
    while time.time() < deadline:
        h = httpx.get(f"{PE.COMFY_URL}/history/{pid}", timeout=15.0).json()
        if pid in h:
            st = h[pid].get("status", {})
            if st.get("status_str") == "error":
                raise RuntimeError(f"comfy error: {st.get('messages')}")
            imgs = h[pid].get("outputs", {}).get(str(save), {}).get("images") or []
            if imgs:
                im = imgs[0]
                raw = httpx.get(f"{PE.COMFY_URL}/view", timeout=60.0, params={
                    "filename": im["filename"], "subfolder": im.get("subfolder", ""),
                    "type": im.get("type", "output")}).content
                return Image.open(io.BytesIO(raw)).convert("RGB")
        time.sleep(0.25)
    raise TimeoutError("comfy did not finish in 300s")


def _png(img):
    b = io.BytesIO()
    img.save(b, format="PNG")
    return b.getvalue()


# Real composer output (db/portrait.compose), one per station AND one per vivid
# trait — so each starter DEMONSTRATES the personality-in-the-face feature and is
# byte-identical to what the game will paint. Edit the mien clause (after the ';'
# in the pose sentence) to feel how a trait changes the read.
STARTERS = {
    "noble woman · devout (Zealous)":
        "colour photograph of a 67-year-old lean woman, a noble, in a great house of old England. shoulder-length grey hair, wide-set brown eyes, a freckled square face. small-breasted, broad shoulders, average arms, trim waist, wearing a gown of deep violet samite with a tight-laced corseted bodice and a wide lace ruff, and long fitted sleeves, an ermine tippet, and a French hood set with pearls. seated in a carved chair, leaning a little to one side, the face turned clearly toward the viewer; a fervent, devout intensity, the eyes alight with faith. a lined face, the skin beginning to loosen at the jaw. behind them a richly appointed chamber, a woven tapestry and carved dark wood, thrown far out of focus. lit by soft directional daylight from a tall leaded window to one side, the light modelling the face in gentle gradations of light and shadow, a warm low-key falloff into the room behind, chiaroscuro. 85mm portrait lens, f/2.8, eye level, shallow depth of field, sharp focus on the eyes. A half-length portrait: the figure seen from the crown of the head down to the waist, the head high in the upper third of the frame, both shoulders and the waist within the picture, the figure centred. A real, lived-in face, the skin natural and unretouched.",
    "noble man · lecher (Lustful)":
        "colour photograph of a 24-year-old strikingly handsome, hard-muscled and powerful young man, the Kingdom of Winterfen, in a great house of old England. waist-length brown hair, wide-set green eyes, a fair heart face, strikingly handsome, fine even features. average shoulders, thin arms, narrow waist, wearing a quilted doublet laced with gold points of antique bronze silk with a falling lace collar, a bejewelled sword at the hip, and a silver axe-amulet of the Thunderer. seated in a carved chair, leaning a little to one side, the face turned clearly toward the viewer; a sly, suggestive glint in the eye and a knowing half-smile. young unlined skin, clear and firm. The hair is brown — NO GREY in it. behind them a richly appointed chamber, a woven tapestry and carved dark wood, thrown far out of focus. lit by soft directional daylight from a tall leaded window to one side, the light modelling the face in gentle gradations of light and shadow, a warm low-key falloff into the room behind, chiaroscuro. 85mm portrait lens, f/2.8, eye level, shallow depth of field, sharp focus on the eyes. A half-length portrait: the figure seen from the crown of the head down to the waist, the head high in the upper third of the frame, both shoulders and the waist within the picture, the figure centred. A real, lived-in face, the skin natural and unretouched.",
    "steward · wrathful (Wrathful)":
        "colour photograph of a 32-year-old plain-faced, slight man, steward, England, 1066. cropped red hair, deep-set hazel eyes, a pale angular face, a plain, homely face, the features heavy and unlovely — not a pretty face. average shoulders, thin arms, narrow waist, wearing the livery of a great household: a well-cut tunic of good bottle green wool over a clean linen shirt, a leather belt bearing a ring of keys, a mantle at the shoulder, a coif of white linen. seated in a carved chair, leaning a little to one side, the face turned clearly toward the viewer; a hard, barely-held anger in the brow and jaw. clear skin, firm, with only the faintest lines at the eyes. The hair is red — NO GREY in it. behind them the interior of a great hall, a trestle and a tally-stick against the wall, thrown far out of focus. lit by soft directional daylight from a tall leaded window to one side, the light modelling the face in gentle gradations of light and shadow, a warm low-key falloff into the room behind, chiaroscuro. 85mm portrait lens, f/2.8, eye level, shallow depth of field, sharp focus on the eyes. A half-length portrait: the figure seen from the crown of the head down to the waist, the head high in the upper third of the frame, both shoulders and the waist within the picture, the figure centred. A real, lived-in face, the skin natural and unretouched.",
    "marshal · kind (Compassionate)":
        "colour photograph of a 24-year-old lean young woman, marshal, England, 1066. long chestnut hair, hooded hazel eyes, a sun-browned, wind-roughened oval face. narrow shoulders, average arms, trim waist, a modest chest, wearing a knee-length hauberk of riveted mail over a padded gambeson, a long sword belted at the hip, bareheaded, a blue surcoat of silk over the mail, gilded fittings on the sword-belt. half-turned, a hand hooked in the sword-belt, the face turned clearly toward the viewer; a warm, gentle look, kind and open eyes. young unlined skin, clear and firm. The hair is chestnut — NO GREY in it. behind them the wall of a hall hung with a round shield and crossed spears, thrown far out of focus. lit by soft directional daylight from a tall leaded window to one side, the light modelling the face in gentle gradations of light and shadow, a warm low-key falloff into the room behind, chiaroscuro. 85mm portrait lens, f/2.8, eye level, shallow depth of field, sharp focus on the eyes. A half-length portrait: the figure seen from the crown of the head down to the waist, the head high in the upper third of the frame, both shoulders and the waist within the picture, the figure centred. A real, lived-in face, the skin natural and unretouched.",
    "officer · proud, frail (Arrogant)":
        "colour photograph of a 54-year-old thin and frail, slight, gaunt man, physician, England, 1066. shoulder-length grey hair, almond blue eyes, a sun-browned, wind-roughened heart face. sloped shoulders, thin arms, narrow waist, wearing the livery of a great household: a well-cut tunic of good slate blue wool over a clean linen shirt, a leather belt bearing a pewter badge of the household, a mantle at the shoulder, a round wool cap. the body and shoulders turned three-quarters away, the head turned back, the face turned clearly toward the viewer; a proud, disdainful set to the mouth, the chin lifted, looking down at the viewer. lines at the eyes and mouth, the face of middle age, the skin still firm. behind them the interior of a great hall, a trestle and a tally-stick against the wall, thrown far out of focus. lit by soft directional daylight from a tall leaded window to one side, the light modelling the face in gentle gradations of light and shadow, a warm low-key falloff into the room behind, chiaroscuro. 85mm portrait lens, f/2.8, eye level, shallow depth of field, sharp focus on the eyes. A half-length portrait: the figure seen from the crown of the head down to the waist, the head high in the upper third of the frame, both shoulders and the waist within the picture, the figure centred. A real, lived-in face, the skin natural and unretouched.",
}

app = FastAPI()


class GenReq(BaseModel):
    prompt: str
    seed: int = 0
    steps: int = 8
    cfg: float = 1.0
    negative: str = ""


def _datauri(img):
    return "data:image/png;base64," + base64.b64encode(_png(img)).decode("ascii")


@app.post("/gen")
def gen(req: GenReq):
    # A seed of 0 is a valid seed, but it makes 'reroll' ambiguous — treat 0 as
    # "pick one for me" so every fresh load still varies.
    seed = req.seed or int.from_bytes(os.urandom(4), "big")
    try:
        img = render(req.prompt, seed, req.steps, req.cfg, negative=req.negative)
    except Exception as e:
        return JSONResponse({"error": str(e)}, status_code=500)
    # Inline the PNGs as data URIs — no /img endpoint, no cache-buster, so a
    # sub-second reroll can NEVER show a stale browser-cached image (which is
    # what "the face never changes" was: two rolls in one clock-second collided
    # on ?t=<seconds>). The seed is echoed so you have ground truth.
    return {"full": _datauri(img), "avatar": _datauri(P.crop_avatar(img)),
            "seed": seed, "w": img.width, "h": img.height}


@app.get("/", response_class=HTMLResponse)
def index():
    import json as _j
    starters_js = _j.dumps(STARTERS)
    first = next(iter(STARTERS.values()))
    return f"""<!doctype html><html><head><meta charset="utf-8">
<title>Portrait bench</title><style>
  :root {{ color-scheme: dark; }}
  body {{ margin:0; background:#15130f; color:#e8e0d0;
    font:14px/1.5 system-ui,sans-serif; }}
  .wrap {{ display:flex; gap:20px; padding:20px; align-items:flex-start; }}
  .left {{ flex:1; min-width:380px; }} .right {{ width:520px; }}
  h1 {{ font-size:16px; margin:0 0 4px; letter-spacing:.02em; }}
  .warn {{ background:#3a2015; border:1px solid #a5542a; color:#f0c9a8;
    padding:8px 10px; border-radius:6px; margin:0 0 12px; font-size:13px; }}
  textarea {{ width:100%; height:340px; box-sizing:border-box; resize:vertical;
    background:#0f0d0a; color:#e8e0d0; border:1px solid #4a4234; border-radius:6px;
    padding:10px; font:13px/1.5 ui-monospace,monospace; }}
  .row {{ display:flex; gap:10px; align-items:center; margin:10px 0; flex-wrap:wrap; }}
  label {{ font-size:12px; color:#b8ad97; }}
  input[type=number] {{ width:110px; background:#0f0d0a; color:#e8e0d0;
    border:1px solid #4a4234; border-radius:5px; padding:5px 7px; }}
  button {{ background:#6b4f2a; color:#f3e9d6; border:1px solid #8a6a3a;
    border-radius:6px; padding:7px 14px; cursor:pointer; font-size:13px; }}
  button:hover {{ background:#7d5d33; }}
  button.ghost {{ background:#2a2620; border-color:#4a4234; color:#cabfa6; }}
  #go {{ font-weight:600; padding:9px 20px; }}
  .starters button {{ margin:0 6px 6px 0; font-size:12px; padding:5px 10px; }}
  .imgs {{ display:flex; gap:18px; align-items:flex-start; }}
  .full img {{ width:360px; border:1px solid #4a4234; border-radius:6px; display:block; }}
  .ava img {{ width:160px; height:160px; border-radius:50%; border:2px solid #6b4f2a;
    display:block; image-rendering:auto; }}
  .cap {{ font-size:12px; color:#9a9080; margin-top:6px; text-align:center; }}
  #status {{ font-size:13px; color:#c8a; min-height:18px; margin-top:8px; }}
  .hint {{ font-size:12px; color:#8f8672; margin-top:2px; }}
</style></head><body>
<div class="wrap">
  <div class="left">
    <h1>Portrait bench — Z-Image, the real graph &amp; crop</h1>
    <div class="warn">⚠ Stop the game backend first — Z-Image needs the whole GPU.</div>
    <div class="starters">
      <label>Load a starter:</label><br>
      <span id="starters"></span>
    </div>
    <textarea id="prompt"></textarea>
    <div class="row">
      <label>seed</label><input type="number" id="seed" value="0">
      <button class="ghost" id="dice">🎲 reroll</button>
      <label>steps</label><input type="number" id="steps" value="8">
      <label>CFG</label><input type="number" id="cfg" value="1" step="0.5">
      <button id="go">Generate</button>
    </div>
    <div class="row" id="negrow">
      <label>negative</label>
      <input type="text" id="negative" style="flex:1; min-width:280px; background:#0f0d0a;
        color:#e8e0d0; border:1px solid #4a4234; border-radius:5px; padding:6px 8px;"
        placeholder="(inert at cfg 1 — raise cfg for it to bite)">
    </div>
    <div class="hint" id="hint">SHIPPING RECIPE: turbo, <b>cfg 1</b>, reroll the seed —
      guidance off, so the seed drives the face and the cast varies. The negative is
      INERT at cfg 1 (don't rely on it; don't put "no X" in the prompt either — at
      cfg 1 it just summons X). Full: set steps 30–50, cfg 3–5, and wait.</div>
    <div id="status"></div>
  </div>
  <div class="right">
    <div class="imgs">
      <div class="full"><div id="fullbox"></div><div class="cap">full 1024×1408</div></div>
      <div class="ava"><div id="avabox"></div><div class="cap">avatar crop (YuNet)</div></div>
    </div>
  </div>
</div>
<script>
const STARTERS = {starters_js};
const $ = id => document.getElementById(id);
$('prompt').value = {first!r};
const sbox = $('starters');
for (const name in STARTERS) {{
  const b = document.createElement('button');
  b.className = 'ghost'; b.textContent = name;
  b.onclick = () => {{ $('prompt').value = STARTERS[name]; }};
  sbox.appendChild(b);
}}
$('dice').onclick = () => {{ $('seed').value = Math.floor(Math.random()*2147483647); }};
$('go').onclick = async () => {{
  $('status').textContent = 'painting…'; $('go').disabled = true;
  const t0 = performance.now();
  try {{
    const r = await fetch('/gen', {{method:'POST', headers:{{'Content-Type':'application/json'}},
      body: JSON.stringify({{prompt:$('prompt').value, seed:+$('seed').value,
        steps:+$('steps').value, cfg:+$('cfg').value,
        negative:$('negative').value}})}});
    const j = await r.json();
    if (j.error) {{ $('status').textContent = '⚠ ' + j.error; }}
    else {{
      $('fullbox').innerHTML = '<img src="'+j.full+'">';
      $('avabox').innerHTML = '<img src="'+j.avatar+'">';
      $('seed').value = j.seed;   // reflect the seed actually used (esp. if it was 0)
      $('status').textContent = 'done in ' + ((performance.now()-t0)/1000).toFixed(1)
        + 's · seed ' + j.seed + ' · cfg ' + $('cfg').value;
    }}
  }} catch(e) {{ $('status').textContent = '⚠ ' + e; }}
  $('go').disabled = false;
}};
</script></body></html>"""


def main():
    print("[bench] starting ComfyUI (this can take ~20-40s the first time)…")
    if not PE.start_comfy():
        print("[bench] WARNING: ComfyUI did not come up. Is it installed at "
              f"{PE.COMFY_DIR}? Is the game backend still holding the GPU?")
    else:
        print("[bench] ComfyUI ready.")
    print(f"[bench] open  http://127.0.0.1:{PORT}   (Ctrl+C to quit)")
    try:
        uvicorn.run(app, host="127.0.0.1", port=PORT, log_level="warning")
    finally:
        print("\n[bench] stopping ComfyUI, releasing the GPU…")
        PE.stop_comfy()


if __name__ == "__main__":
    main()
