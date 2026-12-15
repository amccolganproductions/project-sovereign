# Project Sovereign — New-World Wizard redesign: design-language brief

Prepared 2026-09-29 from the main checkout (`worldtick-clock`, clean tree at HEAD `d8d72fd`), read-only.
Everything below is quoted or measured from the code, not remembered. File paths are relative to
`C:\Users\afoot\Documents\Project Sovereign\` unless absolute.

Reference PNGs sit beside this file (`wizard-design/`); they are listed in section 6.

---------------------------------------------------------------------------------------------------

## 1. THE FOLIO (the parley window) — the look the user likes

**Source of truth.** The approved static design is `docs/parley-folio/Folio.dc.html` (at rest) and
`FolioEmbrace.dc.html` (rose, drawer open); the CSS that ships is `game/src/style/theme.css`
lines ~6256-7954 (folio, wardrobe, pen, cast cards); the DOM is built in `game/src/ui/DialoguePanel.ts`
(constructor, lines 321-363) and the cast cards in `game/src/ui/ParleyRail.ts` (`buildCard`, line 346).
Icons: `game/src/ui/icons.ts`. The whole thing is styled in px inside `#ui`, so the user's `uiScale`
(a CSS `zoom` on `#ui`) scales all of it.

### 1.1 Window layout (at 1600x900, measured on the real CSS)

```
 [ the room, 3D ]      [ cast rail ] [ THE FOLIO PANEL ]
                       246 wide       560 wide x 748 tall (top 56, bottom 96, right 14)
                       right = 14 + panel + 14
```

* **Panel** `.dialogue-panel.folio`: `position:absolute; top:56px; bottom:96px; right:14px` (a `dock-left`
  class flips it). Width `--parley-w` = `min(560px, calc(40 * var(--vw)))` (the folio overrides the legacy
  `min(380px, 30vw)`). A flex column, `overflow:hidden`, `z-index:45`.
* **Column, top to bottom:** corner flourishes (absolute, top-left and mirrored top-right) -> header
  (88px: small-caps kicker "Parley", a rule-lozenge-rule divider, an italic sub-line "Name of Place, hour")
  -> **transcript** `.dlg-log` (flex 1, scrolls, `padding:12px 26px 14px`, `gap:13px`) -> optional strips
  (state band, offer banner, verb chips) -> **tab row** `.dlg-tabs` (43px, six icon tabs; the open tab
  widens and names itself) -> **drawer** `.dlg-drawer` (tiles for the open tab, `max-height:40vh`) ->
  **pen** `.dlg-compose-area` (token chips row + `textarea` 74px tall + a 58px red wax-seal Send).
  Small header buttons (Character / Take Leave / dock-flip / minimise) sit absolutely at the header's top edge.
* **Cast rail** `.parley-rail`: a column of cards floating over the room beside the panel (246px wide,
  `gap:10px`, `max-height:calc(100% - 136px)`). One card per soul in the talk, then a dashed
  "Within earshot" box. The card being addressed gets the gilt double rule and a quill on its portrait.
* Minimised state: `.parley-chip` at the dock edge. **It still wears the legacy look** (brown gradient,
  Cinzel 11px, 0.14em caps, `--gold-bright`) — the chip was never folio-ised.

### 1.2 Every `--fo-*` token (`theme.css:6326-6354`, declared on `#ui`)

| token | value | used for |
|---|---|---|
| `--fo-serif` | `'Cormorant Garamond', Georgia, 'Segoe UI Symbol', serif` | narrator, italic notes, sub-line, drop capital |
| `--fo-sc` | `'Cormorant SC', 'Cormorant Garamond', Georgia, serif` | headings, names, tabs, small buttons, captions (bold small-caps face) |
| `--fo-sans` | `'Alegreya Sans', 'Segoe UI', 'Segoe UI Symbol', sans-serif` | body text, tiles, chips, inputs |
| `--fo-bg` | `#1a1612` | panel and card ground (warm near-black, flat) |
| `--fo-band` | `#17130f` | darker bands (state strip, pen area, disabled-ish surfaces) |
| `--fo-well` | `#1f1a15` | tab row and drawer ground |
| `--fo-tile` | `#241e18` | tiles, offer banners, unselected buttons |
| `--fo-tile-on` | `#2a231c` | hovered / selected tile, active tab |
| `--fo-ink` | `#ece2cc` | primary text (warm ivory) |
| `--fo-muted` | `#b3a48a` | secondary text |
| `--fo-dim` | `#8a7a5c` | tertiary text, small captions, placeholder |
| `--fo-beat` | `#a8997f` | narrator / italic beats |
| `--fo-rule` | `#2e261f` | hairline dividers between regions |
| `--fo-line` | `#3b3128` | resting borders of cards/tiles/rows |
| `--fo-edge` | `#574d42` | stronger borders (inputs, ghost buttons, card hover) |
| `--fo-gold` | `#d6ab52` | the accent text/fill: headings, active tab, primary button fill, drop capital |
| `--fo-gilt` | `#c99a3b` | gilt: frame border, selected borders, focus |
| `--fo-gilt-in` | `#6e5627` | dim gilt: the frame's inner rule, hover-at-rest borders |
| `--fo-rubric` | `#d9725a` | speaker names, warnings/notes (a red-orange "rubric ink") |
| `--fo-you` / `--fo-you-bg` | `#93b6cc` / `#232c33` | the player's own voice (blue-grey) and his bubble |
| `--fo-rose` / `--fo-rose-in` / `--fo-rose-band` | `#c98ba0` / `#6b3b4a` / `#33202a` | "the rose": intimate mode |
| `--fo-tint` / `--fo-tint-in` | `var(--fo-gilt)` / `var(--fo-gilt-in)` | the frame colour; `.folio-rose` swaps both to rose so the whole frame, corners, dividers and band re-tint from ONE variable |
| `--parley-w` | `min(560px, calc(40 * var(--vw)))` | panel width |

Other literals used by the folio: mood chips are dark-tinted pills (`#2c3a45`/`#d3e3ee` default; afraid
`#2a403b`; flirty `#4a2733`; angry `#4a2a22`; sad `#2c3140`; happy `#3d3a22`; calm `#26332c`); bearing chip
`#3d2f47`/`#e6d6f2`; input ground `#211b16`; earshot box `#151210`; wax seal
`radial-gradient(circle at 42% 38%, #a33a2b, #8c2f23 55%, #6d2219)` with text `#f3e6c8`; hover-gold `#f0c86e`.

**Scope trap:** `--fo-*` are declared on `#ui`. The wizard lives in `#menu` (a body-level sibling), so it
cannot see them today. A redesign must hoist the tokens (to `:root`, or to `#menu`/`.menu-layer`) or
redeclare them.

### 1.3 Fonts and where they come from

Bundled, offline (the Electron client has no network). `@font-face` rules at `theme.css:6269-6324`, files in
`game/public/fonts/` (SIL OFL 1.1, licence texts beside them):

| family | files | weights |
|---|---|---|
| Cormorant Garamond | `CormorantGaramond.woff2` (upright), `CormorantGaramond-Italic.woff2` | upright 500-700, italic 400-700 |
| Cormorant SC | `CormorantSC-SemiBold.woff2`, `CormorantSC-Bold.woff2` | 600, 700 |
| Alegreya Sans | `-Regular`, `-Medium`, `-Bold`, `-Italic` `.woff2` | 400, 500, 700, italic 400 |

All `font-display: swap`. The **legacy** menu/HUD face is `Cinzel` (`public/fonts/Cinzel.ttf`, preloaded in
`index.html`; `--font-display: 'Cinzel','Times New Roman',serif`, `--font-body: Georgia,'Times New Roman',serif`).
The wizard currently uses Cinzel + Georgia. **For a standalone HTML mock** the design file loaded the same
families from Google Fonts:
`https://fonts.googleapis.com/css2?family=Cormorant+Garamond:ital,wght@0,500;0,600;0,700;1,500&family=Cormorant+SC:wght@600;700&family=Alegreya+Sans:ital,wght@0,400;0,500;0,700;1,400&display=swap`

Type scale in use (px): kicker 24 (Cormorant SC 700, `letter-spacing:.12em`, gold); sub-line 15-20 italic;
card name 19 SC; tab 16 SC; speaker name 15 SC, `.06em`; body/transcript 17 (Alegreya Sans, line-height 1.5);
input 16; narrator 16-17 italic serif; tile/chip 13; captions 12-15 SC; drop capital 44 serif 700 gold.
Rule of thumb: **names, headings, tabs and buttons are bold small-caps in sentence case (Cormorant SC);
prose is Alegreya Sans; italic Cormorant is reserved for narration, hints and notes.** Wide-tracked
uppercase is used only on the kicker; the wizard's current all-caps tracked Cinzel is the opposite habit.

### 1.4 Shape, edge, shadow, texture

* **No textures, no images, no gradients** in the folio itself (only the wax-seal radial gradient). Flat
  warm-charcoal fills; depth comes from a stack of darker/lighter bands.
* Radii: frame 4px; cards, tiles, inputs, buttons 6px (5px small buttons, 4px inputs in places); the
  pill chips 14px; player bubble `12px 12px 2px 12px`; portrait ring and seal 50%.
* Borders are always 1px, except the seal (2px gilt) and the active tab underline (2px gold).
* Shadows: panel `0 10px 44px rgba(0,0,0,.6)`; cards `0 6px 22px rgba(0,0,0,.5)`; menus
  `0 8px 24px rgba(0,0,0,.55)`; the seal `0 2px 6px rgba(0,0,0,.45)`. No glows on rest states.
* Spacing scale in practice: 4, 6, 8, 10, 12, 14 for gaps/paddings; **18px** side gutter for strips, drawer,
  pen; 22px state band; 26px transcript; 28px header. Row heights: tab 42, seal 58, portrait ring 52.
* Dividers are 1px `--fo-rule` hairlines and darker **bands** (`--fo-band`) rather than boxes.

### 1.5 The 8 most characteristic CSS patterns (copy-ready)

**(1) The gilt double-rule frame** — a 1px gilt border, a 5px gap in the panel's own colour, then a 1px dim-gilt
inner rule, all made with `inset` shadows; the corners are two ruled arcs and a pip (SVG `flourish`), mirrored
with `scaleX(-1)`.
```css
.dialogue-panel.folio {
  background: var(--fo-bg);
  border: 1px solid var(--fo-tint);            /* gilt #c99a3b; rose in .folio-rose */
  border-radius: 4px;
  box-shadow: inset 0 0 0 5px var(--fo-bg), inset 0 0 0 6px var(--fo-tint-in),
    0 10px 44px rgba(0, 0, 0, 0.6);
  overflow: hidden;
  font-family: var(--fo-sans);
  color: var(--fo-ink);
}
.folio-corner { position:absolute; top:8px; width:34px; height:34px; color:var(--fo-tint); pointer-events:none; }
.folio-corner svg { width:100%; height:100%; stroke-width:1.1; }
.folio-corner-l { left:8px; }  .folio-corner-r { right:8px; transform:scaleX(-1); }
```

**(2) Title block: small-caps kicker, rule-lozenge-rule, italic sub-line.**
```css
.folio .dlg-kicker { font-family:var(--fo-sc); font-size:24px; font-weight:700; letter-spacing:.12em; color:var(--fo-gold); line-height:1.1; }
.folio .dlg-divider { display:flex; align-items:center; gap:10px; width:100%; }
.folio .dlg-rule { flex-grow:1; height:1px; background:var(--fo-tint-in); }
.folio .dlg-divider-glyph { width:14px; height:14px; color:var(--fo-tint); }   /* the 'lozenge' icon */
.folio .dlg-sub { font-family:var(--fo-serif); font-style:italic; font-size:15px; color:var(--fo-muted); text-align:center; }
```

**(3) The cast card** — flat card, portrait in a double ring, small-caps name, mood/bearing pills, posture
line; "addressed" adds the mini double rule (the same inset trick as the frame, at 3px+1px).
```css
.parley-rail .pr-card { flex-direction:column; gap:8px; padding:12px; background:var(--fo-bg);
  border:1px solid var(--fo-line); border-radius:6px; box-shadow:0 6px 22px rgba(0,0,0,.5); outline:none; }
.parley-rail .pr-card:hover, .parley-rail .pr-card:focus-visible { border-color:var(--fo-edge); }
.parley-rail .pr-card.addressed { border-color:var(--fo-gilt);
  box-shadow: inset 0 0 0 3px var(--fo-bg), inset 0 0 0 4px var(--fo-gilt-in), 0 6px 22px rgba(0,0,0,.5); }
.parley-rail .pr-ring { width:52px; height:52px; border-radius:50%;
  box-shadow: 0 0 0 2px var(--fo-bg), 0 0 0 4px var(--fo-edge); }            /* gilt when addressed */
.parley-rail .pr-name { font-family:var(--fo-sc); font-size:19px; font-weight:700; color:var(--fo-ink); }
.parley-rail .pr-role { font-family:var(--fo-sc); font-size:12px; letter-spacing:.04em; color:var(--fo-muted); }
.parley-rail .pr-mood { font-size:12px; padding:2px 8px; border-radius:9px; background:#2c3a45; color:#d3e3ee; }
```

**(4) The tab row** — icon tabs on the "well"; the open tab is lit (`tile-on`), underlined 2px gold, widens
(`flex-grow:1.6`) and writes its own name (`::after content:attr(data-label)`); closed tabs write it on hover.
```css
.folio .dlg-tabs { display:flex; margin-top:8px; border-top:1px solid var(--fo-rule); background:var(--fo-well); }
.folio .dlg-tab { flex:1 1 0; height:42px; display:flex; align-items:center; justify-content:center; gap:8px;
  background:transparent; border:0; border-bottom:2px solid transparent; color:var(--fo-beat);
  font-family:var(--fo-sc); font-size:16px; font-weight:700; }
.folio .dlg-tab:hover { color:var(--fo-ink); }
.folio .dlg-tab.active { flex-grow:1.6; background:var(--fo-tile-on); border-bottom-color:var(--fo-gold); color:var(--fo-gold); }
.folio .dlg-tab.active::after { content:attr(data-label); color:var(--fo-ink); }
```

**(5) Tiles / chips (the folio's selectable widget)** — resting = tile ground + 1px line; hover **and** selected
share one look (tile-on + gilt border + ink text); disabled = 0.45 opacity; "this would end the hold" = dashed
rose border; rose variant recolours the icon.
```css
.folio .dlg-tile { display:inline-flex; align-items:center; gap:6px; padding:5px 10px; background:var(--fo-tile);
  border:1px solid var(--fo-line); border-radius:6px; font-family:var(--fo-sans); font-size:13px; color:var(--fo-muted); cursor:pointer; }
.folio .dlg-tile:hover:not(:disabled), .folio .dlg-tile.on { background:var(--fo-tile-on); border-color:var(--fo-gilt); color:var(--fo-ink); }
.folio .dlg-tile:disabled { opacity:.45; cursor:default; }
.folio .dlg-tile.dlg-tile-ends { border-style:dashed; border-color:var(--fo-rose); }
.folio .dlg-pill { font-size:13px; color:var(--fo-ink); background:var(--fo-tile); border:1px solid var(--fo-edge); border-radius:14px; padding:3px 11px; }
.folio .dlg-pill:hover { border-color:var(--fo-gold); color:var(--fo-gold); }
```

**(6) Buttons — quiet ghost + solid gold primary (the offer banner), and the wax-seal Send.**
```css
.folio .dlg-offer { display:flex; align-items:center; gap:10px; margin:8px 18px 0; padding:7px 10px 7px 12px;
  border:1px solid var(--fo-gilt); border-radius:6px; background:var(--fo-tile); font-size:15px; }
.folio .dlg-offer-accept { margin-left:auto; font:inherit; font-size:14px; font-weight:700; color:var(--fo-bg);
  background:var(--fo-gold); border:0; border-radius:5px; padding:6px 12px; }        /* hover: #f0c86e */
.folio .dlg-offer-decline { color:var(--fo-ink); background:transparent; border:1px solid var(--fo-edge); border-radius:5px; padding:6px 12px; }
.folio .dlg-offer-decline:hover { border-color:var(--fo-rose); }
.folio .dlg-send { width:58px; height:58px; border-radius:50%; color:#f3e6c8; border:2px solid var(--fo-gilt);
  background:radial-gradient(circle at 42% 38%, #a33a2b, #8c2f23 55%, #6d2219);
  box-shadow:0 2px 6px rgba(0,0,0,.45), inset 0 0 0 3px rgba(0,0,0,.12); }
.folio .dlg-send:hover:not(:disabled) { border-color:var(--fo-gold); filter:brightness(1.1); }
```

**(7) The pen (input) and the state band.**
```css
.folio .dlg-compose-area { padding:8px 18px 14px; background:var(--fo-band); }
.folio .dlg-input { height:74px; font-family:var(--fo-sans); font-size:16px; line-height:1.45; color:var(--fo-ink);
  background:#211b16; border:1px solid var(--fo-edge); border-radius:6px; padding:9px 11px; resize:none; }
.folio .dlg-input:focus { border-color:var(--fo-gilt); }
.folio .dlg-input::placeholder { color:var(--fo-dim); font-style:italic; }
.folio .dlg-state { display:flex; align-items:center; gap:10px; padding:8px 22px; border-top:1px solid var(--fo-rule);
  background:var(--fo-band); font-size:15px; }
.folio.folio-rose .dlg-state { background:var(--fo-rose-band); }
```

**(8) Typographic ornaments as list marks + the gilt drop capital + speaker names.**
```css
.folio .dlg-name { font-family:var(--fo-sc); font-size:15px; font-weight:700; letter-spacing:.06em; }
.folio .dlg-npc .dlg-name { color:var(--fo-rubric); }                 /* the player's name is --fo-you */
.folio .dlg-dropcap { float:left; font-family:var(--fo-serif); font-size:44px; line-height:.82; font-weight:700; color:var(--fo-gold); margin:4px 1px 0 0; }
.folio .dlg-narration.dlg-beat::before { content:'❧'; color:var(--fo-dim); }   /* ✦ deed (gold), ✧ declined (rose), ⟩ cut-in */
.folio .dlg-player .dlg-text { background:var(--fo-you-bg); padding:8px 14px; border-radius:12px 12px 2px 12px; }
```

### 1.6 Behaviour: hover, focus, active, disabled, motion

* **Hover** is an instant colour/border swap, no transition property anywhere in the folio: tile -> gilt border +
  tile-on ground; ghost button -> gilt/gold border + gold text; card -> `--fo-edge` border; gold-fill buttons ->
  lighter gold `#f0c86e`; a stake segment inverts to gold fill with dark text; the seal brightens 10%.
* **Selected/active** = the hover look made permanent (`.on`, `.active`, `.chosen`): gilt border + tile-on ground
  (+ inset 1px gilt ring on wardrobe rows `.wd-place.active`); an active tab is gold text + 2px gold underline.
* **Focus:** text fields switch their border to `--fo-gilt` (`outline:none`); keyboard-focusable buttons get
  `outline:2px solid var(--fo-gold); outline-offset:2px` (confirm bar) or `1px solid var(--fo-gilt)` (wardrobe
  rows); cards treat focus-visible like hover.
* **Disabled:** `opacity:.45` (tiles, `.dlg-send` .55); wardrobe buttons go `color:#6b604f` with a **dashed**
  `--fo-line` border. "Away/unavailable" cards: dashed border, `--fo-band` ground, opacity .55.
* **Motion:** essentially none. The only two animations in the whole folio: `fo-nudge` (1.6s infinite glow
  `drop-shadow(0 0 5px rgba(214,171,82,.9))` on a tab whose deed the typed line resembles) and the rose fade-out
  (`transition: color 1.6s ease, background-color 1.6s ease` on corners/band/glyph). No slide-ins, no easing on
  hover. A mock should therefore be static and crisp; any motion is an addition.
* **Icons:** inline SVG from `icons.ts`, `viewBox 0 0 24 24`, `fill:none; stroke:currentColor; stroke-width:1.5;
  stroke-linecap:round; stroke-linejoin:round`, strokes only, "medieval-plain, never fantasy — no runes, no
  filigree, no sparkles". Wrapped as `<span class="fo-ico">` (20px; 22px in tabs; 14px in chips/posture).
  Colour is inherited, so states recolour the icon for free. Names available include quill, hand, face, heart,
  die, sceptre, voice, scroll, lozenge, flourish, send, bow, embrace, kiss, chair, kneel, warm, work, gaze, post,
  lie-down, dress, undress (the `⚄` die glyph and Unicode marks `❧ ✦ ✧ ⟩ ⇄` are used as text).

### 1.7 A precedent that already reuses the folio outside the parley: the WARDROBE

`.wardrobe-panel` (`theme.css:7057`, `ui/WardrobePanel.ts`) copies the folio frame and tokens for a *non-dialogue*
window, so it is the nearest existing pattern for a form-like folio screen. Reusable pieces it already defines:
* **Segmented switch** `.wd-switch` (1px `--fo-line` border, 6px radius, `--fo-band` cells, active cell = solid
  `--fo-gold` with `--fo-bg` text, weight 700).
* **Selectable row card** `.wd-card` (`--fo-well` ground, `--fo-line` border, 6px radius; `:hover` border
  `--fo-gilt-in`; `.chosen` = `--fo-tile-on` + gilt border; `.away` = dashed + dim; `.wd-none` = dashed, transparent).
* **Tag** `.wd-tag` (11px, `--fo-edge` border, 8px radius; `.wd-tag-chosen` = solid gold).
* **Footer**: `.wd-foot` (`padding:12px 18px 16px; gap:10px`), `.wd-btn` (ghost, 6px radius, 14px, hover gilt/gold,
  disabled = dashed + `#6b604f`) and the **primary pill** `.wd-put-on` (`color:#f3e6c8; background:#8c2f23;
  border:2px solid var(--fo-gilt); border-radius:22px; padding:10px 20px; font-weight:700`; hover `#a3382a`).
* **Status/error line** `.wd-status` / `.wd-note` (`--fo-rubric`, 12-13px), **section heading** `.wd-owned-title`
  (Cormorant SC 16px 700 `.06em` gold), **sub-heading** `.wd-col-head` (SC 13px `--fo-dim`).
* **A square nudge button** `.wd-pack-move` (32x32, `#241e18` ground, `--fo-edge` border, 5px radius, hover gilt/gold,
  disabled .4) and a **numeric field** `.dlg-purse-n` (72px, `#211b16`, `--fo-edge`, 4px radius) — the closest folio-language
  precedents for a stepper button and a number box. **The folio itself has no stepper, no slider, no select.**
* **Progress pips** `.wd-pips/.wd-pip` (5px tall, 3px radius, `--fo-line`, `.on` = gold).
* A red re-ink variant `.wardrobe-panel.wd-chest` (border `#8c2f23`, inner rule `#5a2a22`, `.wd-chest-warn`
  `#2a1714` ground) for "danger" surfaces.

### 1.8 What is shared with the rest of the game UI, and what is folio-only

| piece | status |
|---|---|
| `@font-face` for Cormorant/Alegreya | global (theme.css), usable anywhere incl. `#menu` |
| `--fo-*` tokens, `.fo-ico`, `.folio*`, `.dlg-*` under `.folio`, `.parley-rail .pr-*`, `.wd-*`, `.wardrobe-panel` | folio family; tokens **scoped to `#ui`** |
| `icons.ts` SVG set + house rules | shared with the radial gesture wheel and the folio tabs |
| legacy tokens `--gold #c9a227`, `--gold-bright #e8c95c`, `--parchment #efe3c4`, `--ivory #f6f0de`, `--wood-dark #2c1f16`, `--danger #e06c4f`, Cinzel, Georgia | HUD, menus, wizard, legacy `.dialogue-panel`/`.pr-card`/`.parley-chip` base rules, tooltips `.ui-tip` |
| `menu.css` `.mm-*` / `.wz-*` | menu layer only (Start, Pause, Settings, Saves, Worlds, Wizard, Forge) — but see 2.5: several are shared across those screens |

---------------------------------------------------------------------------------------------------

## 2. THE CURRENT WIZARD

Code: `game/src/ui/menu/WorldWizard.ts` (1758 lines), `kinAges.ts`, `appearance.ts`; CSS `game/src/style/menu.css`
lines 349-790 (`.wz-*`), primitives at 33-345 (`.mm-*`); DOM helpers `ui/menu/dom.ts` (`el`, `btn`).
Every option list (names, faiths, traits, presets, appearance axes and rules) comes from `GET /api/wizard/options`;
nothing is hardcoded client-side.

### 2.1 Steps (confirmed from `STEPS` in the code: six, Appearance is step V)

`I · The World`, `II · The Ruler`, `III · The House`, `IV · The Soul`, `V · Appearance`, `VI · The Review`.
The Appearance step sits after the Soul because its greying reads the chosen traits.

### 2.2 What each step holds (controls by name; option values as seen on this build)

**I · The World** — *Name of the World* (text, max 40, required, per-field dice "let fate name it");
*Counties* stepper (20-300, step 5, default 100), *Duchies* (2-30, default 10), *Kingdoms* (1-5, default 2), each
with an italic "between lo and hi" hint. No seed field (removed deliberately).

**II · The Ruler** (the longest form: 12 rows unmarried, 18 married, 3.2 screens) — *First Name* (text, max 30,
required, dice; pool follows gender); *Gender* chips Male/Female (also flips Station titles: Count/Countess...);
*Age* stepper (16-70, default 25); *Station* 3 cards (Count, Duke, King, each with a one-line description);
*Faith* 8 chips (Catholicism, Orthodoxy, Sunni Islam, Judaism, Norse Paganism, Tengrism, Slavic Paganism,
Bogomilism) + a doctrine summary line; *Marital Status* chips (Roll of Fate, Unwed, Married, Widowed).
If Married, a framed sub-block: *Consort* name (+dice, "name your consort — or let fate"), *Consort's Age* stepper
(16-70, shows the lord's age until nudged), and, only where the lord's faith allows polygyny, *Further wives*
stepper (0-3 or 0-7 by doctrine, hint "your faith allows more than one wife") with one *Further wife N — age*
kin-age row each. A separate framed block *Concubines* stepper (0..faith cap; independent of marital status) with
one *Concubine N — age* row each. Then *Inclination* chips (Roll of Fate, Heterosexual, Bisexual, Homosexual,
Asexual); *Realm Faith* chips (Roll of Fate + 8) + hint; *World Faiths* chips (Historical, Balanced, One Faith,
Roll of the Gods) + hint; *Country Style* native `<select>` (Default; others disabled "a future epic");
*Starting Wealth* chips (Poor, Modest, Prosperous, Rich; hover tooltips); *Scandal* chips (Sleepy, Ordinary, Lurid;
tooltips).

**III · The House** — *Dynasty* free text (max 40; blank = the capital's name) plus a "pick from the rolls" toggle
that should reveal ~32 dynasty chips (see 2.4: today they are ALWAYS visible); *Capital* text (max 40, required,
dice); *Family Situation* 6 preset cards (Roll of Fate, Full Hearth, Orphan, Widowed with Heir, Large Family,
Forge Your Own) + hint. "Forge Your Own" opens the **kin builder** (a framed sub-block): *Parents* chips (Father
lives — default OFF since 09-29; Mother lives — default on), *Father/Mother age* steppers (label switches to "Father
— dead; the age he would be now" / "would be N now" when dead), *Brothers* count + one *Brother N* age row each,
*Sisters* count + *Sister N* rows, *Twin* chips (No twin / Twin brother / Twin sister) with a "Twin — N (your own
age)" note, *Children* count + *Child N* rows.

**IV · The Soul** — *Soul* traits: 18 rows of opposed groups of 2-4 chips (Chaste/Lustful, Compassionate/Callous,
Zealous/Cynical ... Genius/Intelligent/Unintelligent/Imbecile; picking one clears the others in its row) plus a
*Marks of Fate* row of independent chips (Eccentric, Lunatic, Possessed, Heretic), counter "Soul: n / 4 chosen — leave
empty and fate rolls three"; *Marks of Birth* (limit 2: Beautiful/Handsome, Comely, Homely, Hideous, Strong, Frail as
opposed groups + an independent row Albino, Blind, Clubfooted, Deaf, Dwarf, Giant, Hunchbacked, Lisping, Stuttering); a one-line hover description
panel at the top right; "choose your secrets (spoils the mystery)" toggle revealing *Buried Truths* (limit 2:
Adulterer ... Sterile); *Your Story* textarea (whispered backstory, length from options) + hint. At a limit the
unpicked chips dim.

**V · Appearance** (optional; closed by default) — an italic explainer, a toggle "Advanced: choose how you look" with
a live tally ("N chosen · tastes set"; it opens itself when a returned draft already holds picks). Open: groups
*Build* (Height stepper Random/cm + reset; Build, Body fat, Shoulders, Chest, Arms, Waist, Hips, Legs, Feet,
Buttocks; a static "Weight: derived" row), *Face* (Face shape, Eye shape, Eye colour, Nose, Mouth, Jaw), *Colouring*
(Skin, Hair colour, Hair length, Hair texture), *Facial hair* (men only; a bust field exists for women); each is a
label + chip row beginning with **Random**. Server rules grey out impossible values (with a "greyed — reason" line),
trait-locked fields show the fixed value + "locked — reason", stale picks go red. A "set every feature back to
Random" chip, then *Your tastes*: *Body type* (Any/Slender/Average/Broad/Full-figured), *Hair* (Any/Dark/Brown/
Fair/Red), *Age from* / *Age to* steppers (Any, floor 16, from <= to).

**VI · The Review** — five summary blocks (World, Ruler, House, Soul, Appearance), each with an **Amend** link back
to its step, then two world switches: *Painted portraits* On/Off and *Kin married at the start* On/Off (each with an
explanatory line); a closing hint "When the hammer falls the forge begins — it takes a while." The primary footer
button turns gold "Forge the World".

### 2.3 Frame, sizing, widget vocabulary

**Frame** (`menu.css:349-410`): a two-pane box centred in `.menu-layer` (full-screen `radial-gradient(ellipse at center,
#241a12, #150e08)`): left **step rail** `.wz-steps` (190px, six uppercase Cinzel 11px links; `opacity .6`, active =
gold `opacity 1`, locked = `.35`; unlock = you may go back freely but a later step only opens through a validated
Next) | right column: **body** `.wz-body` (`padding:18px 22px`, scrolls) with a `.wz-head` repeating the step name in
gold Cinzel 14px, and **footer** `.wz-foot` (`padding:12px 16px`, top hairline): `Back` (ghost) `Roll the Dice` (ghost)
`[inline error, flex:1]` `Next` (gold primary on the Review as "Forge the World").

**Real sizing rule:**
```css
.wz-frame { display:flex; width:min(880px, calc(94 * var(--vw))); height:min(560px, calc(86 * var(--vh)));
  background:rgba(24,17,11,.92); border:1px solid rgba(201,162,39,.5); border-radius:6px; overflow:hidden; }
```
That is a **fixed 880x560 box in UI units**. `#menu` is zoomed by `uiScale` (`core/settings.ts`; first-run suggestion
`clamp(round(min(w/1920, h/1080), 1), 1, 1.6)`, applied zoom capped at `innerWidth/1280`), and it is the ONLY
responsive lever — there is one media query in all of menu.css (`max-width:680px`). Measured on this build with a
fresh profile (`layout_metrics.json`):

| viewport | uiScale | frame on screen | share of viewport | body scroll window |
|---|---|---|---|---|
| 1600x900 | 1.0 | 880x560 | 55% x 62% | 491px tall |
| 1920x1080 | 1.0 | 880x560 | 46% x 52% | 491px |
| 2560x1080 | 1.0 | 880x560 | 34% x 52% | 491px |
| 3440x1440 | 1.3 | 1144x728 | 33% x 51% | 493px (unzoomed units) |
| 5120x2160 | 1.6 | 1408x896 | 27.5% x 41.5% | 493px |

The frame never grows with the screen; a 4K user gets a postage stamp unless they raise uiScale. Note `--vw/--vh` are
divided by the scale only on `#ui` and `.intro-layer` (theme.css:105, menu.css:1046) — inside `#menu` they are raw
`vw/vh`, so the `94vw/86vh` caps are in the wrong units once zoom > 1 (harmless at <= 1.3 today; a redesign should
divide by `--ui-scale` the way `.intro-layer` does, or size with `clamp()` on the un-zoomed viewport).

**Body scroll length per step** (frame 560, scroll window 491): World 1.0 screens; Ruler 2.2 (3.2 when married with a
further wife and a concubine); House 1.3 (2.8 with the kin builder open); Soul 2.3; Appearance closed 1.0 / open
2.7 (27 rows, 163 controls); Review 1.3. Control counts in the body: World 8, Ruler 47-61, House 39-68, Soul 81,
Appearance-open 163, Review 7.

**Widget vocabulary and the CSS behind it**

| widget | class | look |
|---|---|---|
| label | `.wz-label` | Cinzel 12px, `.14em` caps, ivory |
| text input | `.mm-input` | `rgba(0,0,0,.35)` ground, 1px `rgba(201,162,39,.45)`, 4px radius, Georgia 14, focus = `--gold-bright` border |
| die (per-field) | `.wz-dice` | 38px square, gold border, U+2684 glyph |
| chip (single/multi select) | `.wz-chip` | pill radius 12, Georgia 12, translucent brown, `.active` = gold gradient fill + gold-bright text; `.wz-chip-dim` = `opacity .35`; `.wz-chip-bad` = danger border/text |
| stepper | `.mm-btn.mm-set-step` x2 + `.wz-stepval` | square-ish 4px buttons (Cinzel 11px "-" and "+"), value in Cinzel 13; disabled = `opacity .4` |
| card | `.wz-card` | 2-column grid, translucent, label (Cinzel) + 10px italic description; `.active` = gold border + faint glow |
| helper text | `.mm-btn-sub` | Georgia 10px italic, `opacity .65`, placed under the control (often flush against the next label) |
| framed sub-block | `.wz-kin` | 1px `rgba(201,162,39,.25)` rectangle, `padding:10px 12px`; age rows inside are indented 14px |
| tag | `.wz-kin-tag` | 11px italic gold-bright ("twin — born with you") at the end of a stepper row |
| inline error | `.wz-error` / `.wz-foot-error` | 11-12px italic `--danger #e06c4f` |
| primary/secondary buttons | `.mm-btn` (+ `-gold`, `-ghost`) | Cinzel 13px `.18em` caps, 4px radius, `rgba(30,21,14,.85)`; hover = gold-bright border + `0 0 14px` glow |

### 2.4 Why it feels clunky — concrete, measured

1. **A small fixed box with an inner scroll.** 880x560 in every window (27-55% of the screen width), so the working
   area is a 491px-tall strip. Ruler is 2-3 screens, Soul 2.3, open Appearance 2.7, kin builder 2.8. Rows are cut
   mid-line at the fold with no fade or scroll cue (see `current-03b`, `current-04a`); a footer error can name a row that is
   off-screen (`current-03f`: "Child 1" is not visible) and the page does not scroll to it.
2. **No hierarchy: one heading style for everything.** A question, a sub-question and a sub-block are all the same
   12px tracked-caps Cinzel label over a control. The only grouping device is a thin rectangle (`.wz-kin`); the step name
   is printed twice (sidebar and `.wz-head`), and again as headings in the Review. Helper text is 10px italic 65% opacity
   flush against the next label, so it reads as the wrong field's caption (`current-02d`: "your liege's faith..." glues
   onto "WORLD FAITHS").
3. **A drawer of half-matching widgets.** Pill chips (12px radius), rectangular steppers, a square die, rectangular ghost
   buttons and cards each have their own radius, font (Cinzel vs Georgia), weight and casing; "not chosen" is `opacity`
   only, so a disabled `random` chip looks like stray text. "Leave it to fate" is spelled five ways: `Random`, `Roll of Fate`,
   `Any`, `random`, `any` — and two dice mean different things (per-field die rerolls THAT field; footer Roll the Dice
   fills only what is EMPTY on this page, is a no-op on Appearance and disabled on the Review).
4. **The kin and household builders are stacks of identical stepper rows.** Father, mother, N brothers, N sisters, twin,
   N children each get a full-width label + `[-] value [+] [random]` line: 4 relatives = 14 fields / 68 controls / 2.8
   screens. The count stepper and its per-person rows look like siblings (only a 14px indent tells them apart), ages move
   in single steps from a default (no typing), the "twin / triplet — born with you" tags sit at the far end in 11px italic, and
   why a `+` is dim (a rule elsewhere) is never said until it turns red afterwards.
5. **Ruler and Soul are unsorted piles.** Ruler mixes identity (name, gender, age, station), three faith questions (Faith
   and Realm Faith share the same 8 chips; World Faiths is a third), household, taste, wealth and scandal in one column.
   Soul is 18 rows of 2-4 opposed chips at ragged widths with no heading of their own (only a tiny counter line), its
   description panel pinned at the top right far from the hovered chip, and inconsistent group headings ("Marks of Birth"
   appears twice: once as a counter line, once as the independent chips' label). Appearance is 27 label+chip rows with no
   picture or summary of the resulting person.
6. **Old-theme feel, not the folio's.** Wide-tracked all-caps Cinzel + Georgia, translucent gold hairlines at 25-55%
   opacity, glow-on-hover buttons and opacity-based states read as a settings screen from the HUD's era; the parley,
   wardrobe and cast cards have moved to flat warm ink, small-caps names, gilt double rules and quiet buttons. The wizard
   is now the visible outlier at the very start of the game. (Also a live defect: `rolls.hidden = true` on `.wz-chips`
   loses to `.wz-chips{display:flex}`, so the ~32 dynasty chips are always shown and the "pick from the rolls" toggle
   does nothing visible — see `current-03`.)

### 2.5 Constraints on how a redesign may be built

* `menu.css` classes are **shared with other screens**: `.wz-step` and `.mm-set-tabs` drive the Settings tabs
  (`SettingsScreen.ts:45`), `.wz-chip` is a read-only badge on the worlds list (`LoadWorldScreen.ts:76`), `.mm-set-step`,
  `.mm-input`, `.mm-btn*` serve Settings, Saves and Load. Add **new scoped classes** (e.g. `.wz2-*`) instead of restyling `.wz-*`.
* `game/test/menu-probe.spec.ts` pins the wizard by selector and role: `.wz-frame`, `.wz-foot`, `.wz-body`, buttons named
  `/next|forge/i`, `/roll the dice/i`, `Widowed`, `Unwed`, `/forge the world/i`; it clicks Roll the Dice + Next five times to
  reach the Review; asserts an in-place chip re-render keeps `.wz-body`'s `scrollTop`, a new page starts at 0; `Escape` backs
  out to the start menu without forging. Keep those hooks (or update the spec in the same change).
* Tokens: hoist `--fo-*` out of `#ui` (2.1 above) or redeclare them under `.menu-layer`. The `@font-face` rules are global.
* Vite never typechecks; run `npm run typecheck` in the main checkout.

---------------------------------------------------------------------------------------------------

## 3. HARD CONSTRAINTS — every interactive feature a mockup must show

### 3.1 Frame and flow
* Six steps in a rail (I World, II Ruler, III House, IV Soul, V Appearance, VI Review); the active step is marked;
  steps beyond the furthest validated one are locked (dim, disabled); earlier steps are always re-enterable; the Review's
  "Amend" links jump back.
* **Back** (disabled on step I), **Roll the Dice** (page-level; disabled on the Review), **Next** (becomes a distinct gold primary
  "Forge the World" on the Review, and "The forge is lit..." while sending). **Never forge from a mockup.**
* **Footer message slot** for `validateStep` errors, verbatim texts: `The page wants more ink — see the marked fields.`
  (inline: `a world must bear a name`, `your sovereign needs a name`, `the capital needs a name`);
  `These ages cannot stand: Child 1, Sister 2 — see the marked rows.` (kin ages; names are field labels);
  `These looks cannot stand: Nose, Jaw — see the marked rows.` (Appearance; also force-opens "Advanced"); on the
  final forge: 409 "Another world is already being forged — wait for it or abandon it.", 422 the server's detail,
  otherwise `The forge did not answer — ...`. Forging re-validates steps I-V and bounces to the first failing one.
* Loading/failed-load screens: "The heralds are fetching the rolls..." (pulsing) and "The rolls would not open — is the backend
  awake?" with Retry / Return.
* A draft handed back from a failed forge restores every field, unlocks all steps and lands on the Review.
* `Escape` leaves the wizard for the main menu; in-place edits keep the reader's scroll position; turning the page resets to the top.

### 3.2 Roll the Dice semantics (per step, "fills only what is empty, never overwrites what was typed")
* I: names the world if empty. II: names the ruler if empty (pool follows gender). III: fills Dynasty and Capital if empty.
  IV: rolls 3 traits if none are chosen (one per opposed pair). V: nothing (Random already is fate's). VI: disabled.
* Small per-field die (`⚄`, tooltip "let fate name it / name them") rerolls **that** field even if filled: world name, first
  name, consort name, capital.

### 3.3 Per-step control checklist
See 2.2. In particular a mockup must show, at least once each: text fields with dice; numeric steppers with a hint
("between 20 and 300"); single-select chips; card grids (Station, Family Situation) with descriptions; the faith doctrine summary line;
the conditional reveals (Married -> consort block; polygynous faith -> Further wives; faith concubine cap -> Concubines; Forge Your
Own -> kin builder; "choose your secrets" -> Buried Truths; "Advanced: choose how you look" -> the look rows + tastes); the
counter lines ("Soul: 2 / 4 chosen — leave empty and fate rolls three"); dimming at a pick limit with the message
"only N may be chosen here — unpick one first."; the hover description of a trait.

### 3.4 Kin ages (`game/src/ui/menu/kinAges.ts`; mirror of `backend/db/kin_ages.py`) — the behaviours that must not regress
* Every age field defaults to **Random** (`null`, "fate rolls it"). Rows: Father, Mother, Brother N, Sister N, Child N (House step);
  Consort, Further wife N, Concubine N (Ruler step). A "random" reset control per row, disabled when already Random.
* First `+`/`-` from Random lands on a per-field default (parents: lord's age + 25; child: max(0, lord - 20); siblings, consort,
  wives, concubines: the lord's age); every later press moves to the **nearest age the rules still allow**, skipping the impossible.
  A button with nowhere left to go is **greyed/disabled** (e.g. Mother's `+` at her ceiling).
* Ranges: father 16-100, mother 16-115, siblings 0-100, children 0-100, consort/wives/concubines 16-70.
* Rules R1-R7 (all shown by greying, never by silent refusal): no age more than 3 times in the brood (the lord counts; same for
  children); mother M: every sibling b with M-45 <= b <= M-16; father F: b <= F-16; no mother chosen: siblings' spread <= 29 years;
  child C: 0 <= C <= lord-16 (female lord also C >= lord-45; married male lord: some wife of known age w with w-45 <= C <= w-16);
  household 16-70; integers only.
* **Tags:** a sibling who shares an age with the lord or another sibling shows "twin" / "triplet"; when the age equals the
  lord's, "twin — born with you" / "triplet — born with you"; the same for children ("twin", "triplet").
* **Twin chips** (No twin / Twin brother / Twin sister): a chip that would make four born at once is dimmed with the tooltip
  "three are born at your age already — one birth brings no more"; a chosen twin adds the line "Twin — N (your own age)" (+ " · triplet").
* Father is **dead by default** (09-29): the age label reads "Father — dead; the age he would be now", or "Father — would be N now";
  the age still obeys the same rules.
* **Stale picks are flagged red, never cleared:** changing the lord's age (or a trait/faith/count) after ages were picked
  turns the offending value red with an inline reason ("Child 1 (5) must be 0 to 1 — you are 17, and a parent is at least 16
  years older") and Next names those rows in the footer. Household ages are policed on the Ruler step, family ages on the House step.
* Shrinking a count trims that list of ages; growing pads with Random; a non-custom preset sends no kin ages.
* The Review shows an "Ages:" line: `father (dead, would be) Random · mother 50 · brothers 25 · sisters 25, 22 · children 5`
  (chosen ages as numbers, "Random" where fate rolls) and separate "Consort:/Concubines:" lines with their ages.

### 3.5 Appearance (`appearance.ts`) constraints
* Nothing is hand-mirrored: axes, values and bans come from the server. Every control has a **Random** state (the default) and
  the whole step may stay closed; picks that a trait later forbids are red, greyed values carry the reason line, trait-locked fields
  show the fixed value plus "locked — reason", axes that do not apply (bust for a lord, facial hair for a lady) are hidden; Height is
  a numeric stepper with a Random reset; Weight is a non-editable "derived" note; "set every feature back to Random"; tastes: Body type,
  Hair, Age from / Age to (Any by default, floor 16, from never above to).

### 3.6 Review
Five summary blocks with Amend, the two On/Off world switches (Painted portraits; Kin married at the start), the "hammer falls" hint,
the disabled Roll the Dice, the gold Forge button.

---------------------------------------------------------------------------------------------------

## 4. Suggested translation of the wizard into the folio's language (non-binding starting points)

| wizard need | folio precedent to lift |
|---|---|
| window shell | `.dialogue-panel.folio` frame (gilt double rule, 4px, corner flourishes); centre it, size it to the screen, not to 880x560 |
| title | kicker "Forge a New World" (SC 24, `.12em`, gold) + lozenge divider + italic sub-line naming the step |
| step rail | the tab row: icon + small-caps label, active tab widens, gold underline, `--fo-tile-on` ground |
| chips (single/multi) | `.dlg-tile` / `.dlg-pill` (selected = gilt border + tile-on) |
| option cards (Station, Family Situation) | `.wd-card` / `.pr-card` (flat, `--fo-line`, chosen = gilt + inset 3px/1px inner rule) |
| primary / secondary buttons | `.wd-put-on` pill or `.dlg-offer-accept` (gold fill, dark text) / `.wd-btn` ghost |
| stepper | `.wd-pack-move` 32px square buttons around a small-caps value; "random" as a pill (`.wd-tag`) |
| text fields | `.dlg-input` ground `#211b16`, `--fo-edge` border, gilt on focus, italic dim placeholder |
| explanatory text | Cormorant italic `--fo-beat`; error/warning = `--fo-rubric` (`.wd-status`) |
| Roll the Dice | the seal (58px wax-red disc, gilt ring) is the one existing "primary round" object |
| bands | `--fo-band` strips for summary/status lines; `--fo-rule` hairlines between regions |
| rose | irrelevant to the wizard; keep gilt |

---------------------------------------------------------------------------------------------------

## 5. Caveats when reading the screenshots

* All wizard PNGs are from the real client on the main checkout (`worldtick-clock`), headless Chromium, 1600x900, fresh profile (uiScale 1.0),
  a world **copy** on backend `:8041`, vite `:5191`, no LLM. Options are the live `/api/wizard/options` payload.
* Nothing was forged. The Review's Forge button was never pressed.
* The folio references are a **static DOM built from the shipped classes** with the real `theme.css`, real `icons.ts` and real fonts
  (not a live parley — the look bench has no parley state). It faithfully shows the CSS; it does not show behaviour.

---------------------------------------------------------------------------------------------------

## 6. Screenshot index (all under `C:\Users\afoot\.claude\jobs\90c98787\tmp\wizard-design\`)

1600x900 unless stated. `layout_metrics.json` holds the measurements quoted in 2.3.

| file | shows |
|---|---|
| `current-00-start-screen.png` | the main menu layer the wizard opens over |
| `current-01-world.png` | Step I as it opens: sidebar, dice beside the name, three steppers |
| `current-01b-world-validation.png` | Next with the realm unnamed: inline error + footer message |
| `current-02-ruler-top.png` | Step II top: name, gender, age, station cards, faith (cut at the fold) |
| `current-02b-ruler-wife-concubine.png` | Step II, Married + Tengrism: consort block, one further wife (age set) and one concubine (age set) |
| `current-02c-ruler-bottom.png` | Step II scrolled to the bottom: inclination, realm faith, world faiths, style, wealth, scandal |
| `current-02d-ruler-full-length.png` | Step II whole page, married + wife + concubine (880x1624, frame only, grown to full height) |
| `current-03-house-presets.png` | Step III: dynasty (chips always visible: the hidden-attribute bug), capital, preset cards |
| `current-03a-house-dynasty-rolls.png` | Step III after clicking "pick from the rolls" (nothing changes visibly) |
| `current-03b0-house-kin-builder-defaults.png` | Forge Your Own just opened: 1 brother, 2 sisters, 1 child, ages all Random |
| `current-03b-house-kin-builder.png` | Kin builder with ages set: mother 50, Sister 1 = lord's age ("twin - born with you"), Sister 2 + Brother 1 share 22 ("twin"), Child 1 = 5 |
| `current-03c-house-kin-builder-bottom.png` | Kin builder scrolled to the bottom: twin chips, children |
| `current-03d-house-kin-builder-full-length.png` | Whole House step with the kin builder open (880x1425) |
| `current-03e-house-twin-chip-dim.png` | Brother 1 + Sister 1 at the lord's age: "triplet - born with you" tags, Twin brother/sister chips dimmed |
| `current-03f-house-red-flag-refusal.png` | After the lord's age dropped to 17: footer refusal "These ages cannot stand: Child 1" (the row itself is off-screen) |
| `current-03g-house-red-flag-row.png` | Same state, scrolled to the flagged row: red value, dim "+", inline reason |
| `current-04-soul.png` | Step IV: 18 rows of opposed trait chips, hover-description panel top right |
| `current-04a-soul-picked-hover.png` | Two traits picked (gold chips, "Soul: 2 / 4 chosen"), a third hovered |
| `current-04b-soul-bottom-secrets.png` | Step IV scrolled down with the secrets drawer open, Your Story |
| `current-04c-soul-full-length.png` | Whole Soul step incl. secrets drawer (880x1363) |
| `current-05-appearance-closed.png` | Step V as first shown: closed behind "Advanced: choose how you look" |
| `current-05b-appearance-open.png` | Step V open: label + chip rows, Height stepper |
| `current-05c-appearance-bottom-tastes.png` | Step V scrolled to the bottom: reset chip, Your tastes |
| `current-05d-appearance-full-length.png` | Whole Appearance step open (880x1415) |
| `current-06-review.png` | Step VI: five summary blocks with Amend, gold Forge the World (not pressed) |
| `current-06a-review-bottom.png` | Review scrolled to the two On/Off world switches |
| `current-06b-review-full-length.png` | Whole Review (880x688) |
| `current-wide-1920x1080-ruler.png` | Step II at 1920x1080 (1920x1080 px) - the same 880x560 box |
| `current-wide-3440x1440-ruler.png` | Step II at 3440x1440 (3440x1440 px), uiScale 1.3 - a 1144x728 box |
| `folio-reference.png` | THE FOLIO: shipped CSS on a static DOM - panel + cast rail + earshot box, gilt |
| `folio-reference-rose.png` | The same with `.folio-rose` / `.rose` (one variable recolours frame, corners, divider, band, bubble) |

Driver copies (not part of the deliverable) are in `wizard-design/_driver/` (`boot_and_run2.py`, `wizshots2.mjs`,
`folioshot.mjs`, run logs, `notes.json`).
