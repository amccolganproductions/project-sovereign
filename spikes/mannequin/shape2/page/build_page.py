"""Build the People Look Bench page: out/page/index.html + out/page/img/*.jpg.

    python build_page.py

Every image opens full size on click and carries its own comment box, stored
in the artifact's db (collection `comments`, one doc per image id). An image
whose source file does not exist yet is skipped, so the page can be rebuilt
as lanes land.
"""
import html
import json
import pathlib

from PIL import Image

HERE = pathlib.Path(__file__).resolve().parent
SPIKE = HERE.parent.parent
OUT = SPIKE / "out"
PAGE = OUT / "page"
IMG = PAGE / "img"
IMG.mkdir(parents=True, exist_ok=True)

people = {p["cid"]: p for p in json.loads((HERE.parent / "people_raw.json").read_text(encoding="utf-8"))}
adults = [p for p in people.values() if p["age_years"] >= 16]


def people_caption(k):
    chunk = adults[k * 4:k * 4 + 4]
    return " · ".join(f"<b>{html.escape(p['name'])}</b> ({p['age_years']:.0f}): {html.escape(p['describe'].split(';')[0])}"
                      f"; {html.escape(p['describe'].split(';')[1].strip()) if ';' in p['describe'] else ''}"
                      for p in chunk)


VIEW = SPIKE / "view" / "out"
SECTIONS = [
    dict(id="proportions", title="Proportions: the grid",
         lede="The gate. Three frames, each with three waist and hip settings from the sheet's own words. "
              "Every body is solved until it measures to targets set against that person's own height, weight and sex, "
              "so wide hips are wide for her frame. Full-detail mesh, plain clay, faces ignored for now.",
         images=[
             ("grid_F", OUT / "shape2" / "grid_F.png", "Women: thin, average, heavy",
              "Columns: narrow waist with wide hips, average, thick waist with narrow hips. Each shown front and three-quarter."),
             ("grid_M", OUT / "shape2" / "grid_M.png", "Men: thin, average, heavy",
              "Same columns. A man's hips answer the word half as far as a woman's."),
             ("tone", OUT / "shape2" / "tone.png", "Tone: frail, ordinary, wiry, strong",
              "New on 11 November. The sheet has no muscle value, so tone is read from the arm, chest and fat words, "
              "the Strong and Frail traits, age, and a working or fighting role."),
         ]),
    dict(id="people", title="Real people against their sheets",
         lede="Twenty-odd adults from real worlds, each solved from their own sheet. Read the line under each sheet "
              "and say where the body does not match the words.",
         images=[(f"people_{k}", OUT / "shape2" / f"people_{k}.png", f"Sheet {k + 1}", people_caption(k))
                 for k in range((len(adults) + 3) // 4)]),
    dict(id="mesh", title="The new mesh and head",
         lede="8,688 triangles in one skin, up from 2,606, spent on the face, chest, shoulders and hands. "
              "The head keeps skull, jaw, chin, nose, brows and sealed lips; only the eyes are filled.",
         images=[
             ("heads_a", OUT / "ship" / "heads_a.png", "Heads: infant, child, two women", "Front, three-quarter, profile."),
             ("heads_b", OUT / "ship" / "heads_b.png", "Heads: four more", "Front, three-quarter, profile."),
             ("flat_body", OUT / "ship" / "flat_body.png", "Where the triangles go", "Flat-shaded with the edges showing."),
             ("ship_grid", OUT / "ship" / "grid_34.png", "The grid bodies on the new mesh", "Three-quarter view."),
             ("torso", OUT / "ship" / "torso.png", "Chests and bellies", "Full-detail skin beside the new mesh."),
         ]),
    dict(id="wardrobe", title="New clothes on the new bodies: first pass",
         lede="Overnight, 11 November. The eight sample souls on the new mesh and head, in the carved wood look, "
              "wearing new pieces taken from what the painted portraits wear: a fitted gown with hanging sleeves, "
              "fur, a chain of office, plate over mail, belts with buckles and pouches, a sword, a cross. "
              "Skin is painted from each sheet's complexion. Heads are bare here; hair and beards follow below when they land.",
         images=[
             ("w4_portrait_b", OUT / "page_src" / "w4_portrait_b.png", "Fourth pass: knight, thin man, steward, child",
              "Newest, and the answer to your shoulders note. A squared shoulder point, sleeves that hang straight from it, clean armholes, necklines at the base of the neck, the knight's shoulder as stacked plates. Compare with the third pass below."),
             ("w4_portrait_a", OUT / "page_src" / "w4_portrait_a.png", "Fourth pass: king, lady, friar, commoner woman",
              "Known wrong: the red shard at the king's left shoulder; the heaviest woman's bodice is boxy."),
             ("w4_lineup", OUT / "page_src" / "w4_lineup.png", "Fourth pass: everyone in a row", ""),
             ("w4_close", OUT / "page_src" / "w4_close.png", "Fourth pass: medium distance", ""),
             ("w4_hall", OUT / "page_src" / "w4_hall.png", "Fourth pass: the game camera", ""),
             ("shoulders_ab", OUT / "page_src" / "shoulders_ab.png", "Shoulders before and after, all eight",
              "Plain preview renders, before on the left of each pair. Mid-chest to the top of the head."),
             ("shoulder_words", OUT / "page_src" / "shoulder_words.png", "The sheet's shoulder words through cloth",
              "Five men identical except for shoulders: sloped, narrow, average, broad, massive, in the same tunic. Only massive and broad stand out; the body solve itself separates them by only a few centimetres. Say if you want this exaggerated."),
             ("w3_portrait_a", OUT / "page_src" / "w3_portrait_a.png", "Third pass: king, lady, friar, commoner woman",
              "The king's hood is dropped under his fur mantle, leaving an ermine band, the chain and the beard. The lady's collar is rows of fur tufts. The new pieces hang instead of clinging. Known wrong: shoulders (in progress), a red shard at the king's left shoulder."),
             ("w3_portrait_b", OUT / "page_src" / "w3_portrait_b.png", "Third pass: knight, thin man, steward, child",
              "Knob curls on the thin man; the child's long hair as one carved mass. Known wrong: shoulders; the dark band at the knight's brow is his hair's fringe under the coif and reads like a visor."),
             ("w3_lineup", OUT / "page_src" / "w3_lineup.png", "Third pass: everyone in a row", ""),
             ("w3_close", OUT / "page_src" / "w3_close.png", "Third pass: medium distance", ""),
             ("w3_hall", OUT / "page_src" / "w3_hall.png", "Third pass: the game camera", ""),
             ("w2_lineup", OUT / "page_src" / "w2_lineup.png", "Second pass: everyone in a row", "All lanes combined for the first time: heads with hair, beards and coverings; the older garments now hang and carry trim."),
             ("w2_close", OUT / "page_src" / "w2_close.png", "Second pass: medium distance", ""),
             ("w2_portrait_a", OUT / "page_src" / "w2_portrait_a.png", "Second pass: heads and shoulders", "Known wrong here: the king's neck is a tangle of beard, hood, mantle and fur; the new wardrobe pieces still cling to the body; shoulders."),
             ("w2_portrait_b", OUT / "page_src" / "w2_portrait_b.png", "Second pass: heads and shoulders, second row", "Known wrong: the child's long hair hangs as stiff strips; shoulders."),
             ("w2_hall", OUT / "page_src" / "w2_hall.png", "Second pass: the game camera", ""),
             ("w1_lineup", OUT / "page_src" / "w1_lineup.png", "First pass: everyone in a row", "Bare heads. King, lady, knight, steward, friar, two commoners, a child, and the bare neutral body."),
             ("w1_close", OUT / "page_src" / "w1_close.png", "King, lady and friar", "Medium distance."),
             ("w1_portrait_a", OUT / "page_src" / "w1_portrait_a.png", "Heads and shoulders", "As close as a conversation brings the camera."),
             ("w1_portrait_b", OUT / "page_src" / "w1_portrait_b.png", "Heads and shoulders: knight, thin man, steward, child", ""),
             ("w1_hall", OUT / "page_src" / "w1_hall.png", "The game camera", "The distance a player normally sees people from."),
             ("hair_catalogue", OUT / "page_src" / "hair_catalogue.png", "Long hair, plaits and braids", "Shoulder bob, long, wavy, curly, waist-length, one plait, two plaits, coiled braids, crown braid, and the plait and crown braid with a ribbon. Three hair colours."),
             ("hair_back", OUT / "page_src" / "hair_back.png", "The same from behind", ""),
             ("hair_short", OUT / "page_src" / "hair_short.png", "Short hair", "Shorn, balding, cropped, curly, the bowl cut, the tonsure, bobs."),
             ("beard_catalogue", OUT / "page_src" / "beard_catalogue.png", "Beard catalogue", ""),
             ("face_paint", OUT / "page_src" / "face_paint.png", "Option: stylised painted eyes and brows", "Off by default. Bare face beside each design."),
             ("heads_small", OUT / "page_src" / "heads_small.png", "Heads at the size a player usually sees them", ""),
         ]),
    dict(id="pairs", title="Before and after, piece by piece",
         lede="Each image is the same camera before and after one overnight fix. These are plain preview renders, not the game's renderer.",
         images=[
             ("ab_king_neck", OUT / "page_src" / "keep" / "ab_king_neck_threequarter.png", "The king's neck", "Hood dropped under the fur mantle; a flat ermine band; the chain lifted onto it."),
             ("ab_lady_collar", OUT / "page_src" / "keep" / "ab_lady_collar_threequarter.png", "The lady's collar", "Fur rebuilt as rows of tufts; the wimple lies over it."),
             ("ab_placket", OUT / "page_src" / "keep" / "ab_placket_tunic_front.png", "The placket tunic", "Cloth hangs from the chest instead of following it."),
             ("ab_overtunic", OUT / "page_src" / "keep" / "ab_overtunic_front.png", "The overtunic", ""),
             ("ab_gown", OUT / "page_src" / "keep" / "ab_gown_bodice_heaviest_threequarter.png", "The gown bodice on the heaviest woman", "Relief gone, but the bodice is boxy."),
             ("ab_long_hair", OUT / "page_src" / "keep" / "beforeafter_long_threequarter.png", "Long hair", "From two stiff strips to one carved mass."),
             ("ab_curly", OUT / "page_src" / "keep" / "beforeafter_curly_threequarter.png", "Curly hair", "From a melted mass to separate knobs."),
             ("ab_shoulders", OUT / "page_src" / "keep" / "ba_dressed_front.png", "Rest pose: arms-out against relaxed standing", "The structural shoulder change. The visible gain is small; a tailoring pass on the shoulder line is running."),
         ]),
    dict(id="looks", title="Surface looks, in the game's renderer",
         lede="Same figures, same hall light, three ways of answering it. These are rendered by the game's own engine.",
         images=[
             ("E_close", VIEW / "E" / "close.png", "Flat colour, lit by the room", "Colour only; the room's light, a soft crease shade and a thin rim do the modelling."),
             ("D_close", VIEW / "D" / "close.png", "Carved and painted wood", "Chisel planes, limewood grain on bare skin, chalky paint, a dark wash in the cuts."),
             ("F_close", VIEW / "F" / "close.png", "Flat colour only (control)", "What flat colour looks like when the light does no work."),
             ("B_close", VIEW / "B" / "close.png", "September's painted miniature", "For comparison."),
             ("E_hall", VIEW / "E" / "hall_game_cam.png", "Flat colour, lit: the game camera", "The distance a player normally sees people from."),
             ("D_hall", VIEW / "D" / "hall_game_cam.png", "Carved wood: the game camera", ""),
             ("E_lineup", VIEW / "E" / "lineup.png", "Flat colour, lit: everyone in a row", ""),
             ("D_lineup", VIEW / "D" / "lineup.png", "Carved wood: everyone in a row", ""),
         ]),
]

SECTIONS.append(dict(
    id="hair5", title="Hair, fifth pass: curly, wavy, shorn, beards",
    lede="11 November, from your two reference pictures and your notes on the fourth pass. Every pair is BEFORE on the "
         "left and AFTER on the right, same pose and camera, in the carved wood look. Passed by you on 11 November (\"acceptable for now\") and merged. "
         "Long curly and long wavy are shown on test outfits (none of the eight wears them), marked (test).",
    images=[
        ("h5_curly", OUT / "page_src" / "h5_curly.jpg", "Curly: ringlets in place of the knob lattice",
         "Each ringlet is a twisted tube with its own length, size and twist; broad swept curls over the crown."),
        ("h5_wavy", OUT / "page_src" / "h5_wavy.jpg", "Wavy: a side parting and broad S-shaped ribbons",
         "Straight long hair and the wavy tonsure are unchanged (bottom row)."),
        ("h5_shorn_vs_bald", OUT / "page_src" / "h5_shorn_vs_bald.jpg", "Shorn with some body, or bald: your choice",
         "Shorn now stands 12 mm over the crown with a step at the hairline. Bald is no hair piece at all."),
        ("h5_beards", OUT / "page_src" / "h5_beards.jpg", "Beard bottoms",
         "The full beard ends in a broad round U; the knight's long beard falls as one wedge over his plate."),
        ("h5_game_distance", OUT / "page_src" / "h5_game_distance.jpg", "From the game camera", ""),
    ]))

SECTIONS.append(dict(
    id="fit5", title="Clothes, fifth pass: your fit settings",
    lede="11 November, evening. The same eight people, re-baked with the settings you saved in the Fit Studio "
         "(looseness cut right down, the hang nearly off, belts drawing the cloth in at the waist) and the fixes "
         "from your session: cloaks laid on the shoulders, sleeves that lie on the arm, a belt that closes on the "
         "cloth, collars that stay whole. Compare with the fourth-pass images in the next section but one. "
         "The hair is the fifth-pass hair you passed (curly ringlets, shorn with some body, the new beard bottoms), merged in.",
    images=[
        ("w5_portrait_b", OUT / "page_src" / "w5_portrait_b.png", "Fifth pass: knight, thin man, steward, child", ""),
        ("w5_portrait_a", OUT / "page_src" / "w5_portrait_a.png", "Fifth pass: king, lady, friar, commoner woman", ""),
        ("w5_lineup", OUT / "page_src" / "w5_lineup.png", "Fifth pass: everyone in a row", ""),
        ("w5_close", OUT / "page_src" / "w5_close.png", "Fifth pass: medium distance", ""),
        ("w5_hall", OUT / "page_src" / "w5_hall.png", "Fifth pass: the game camera", ""),
    ]))

ORDER = {"fit5": 0, "hair5": 1, "wardrobe": 2}
SECTIONS.sort(key=lambda x: ORDER.get(x["id"], 2))

NOTES = (HERE / "notes.html").read_text(encoding="utf-8") if (HERE / "notes.html").exists() else ""


def jpg(src, name, max_w=3000):
    im = Image.open(src).convert("RGB")
    if im.width > max_w:
        im = im.resize((max_w, round(im.height * max_w / im.width)), Image.LANCZOS)
    dst = IMG / f"{name}.jpg"
    im.save(dst, quality=86, optimize=True)
    return f"img/{name}.jpg", im.width, im.height


body, nav, files = [], [], []
for s in SECTIONS:
    cards = []
    for iid, src, title, cap in s["images"]:
        if not pathlib.Path(src).exists():
            continue
        rel, w, h = jpg(src, iid)
        files.append(rel)
        cards.append(f"""
<figure class="shot" data-id="{iid}">
  <button class="open" type="button" aria-label="Open {html.escape(title)} full size"><img src="{rel}" width="{w}" height="{h}" loading="lazy" alt="{html.escape(title)}"></button>
  <figcaption><h3>{html.escape(title)}</h3><p>{cap}</p></figcaption>
  <div class="note"><label for="c-{iid}">Your comment on this image</label>
    <textarea id="c-{iid}" rows="2" placeholder="What is right, what is wrong"></textarea>
    <div class="row"><button class="save" type="button">Save comment</button><span class="state" aria-live="polite"></span></div></div>
</figure>""")
    if not cards:
        continue
    nav.append(f'<a href="#{s["id"]}">{html.escape(s["title"].split(":")[0])}</a>')
    wide = " wide" if s["id"] in ("proportions", "people", "wardrobe", "hair5", "fit5") else ""
    body.append(f'<section id="{s["id"]}"><h2>{html.escape(s["title"])}</h2><p class="lede">{s["lede"]}</p>'
                f'<div class="shots{wide}">{"".join(cards)}</div></section>')

page = (HERE / "template.html").read_text(encoding="utf-8")
page = page.replace("<!--NAV-->", "".join(nav)).replace("<!--BODY-->", "\n".join(body)).replace("<!--NOTES-->", NOTES)
(PAGE / "index.html").write_text(page, encoding="utf-8", newline="")
(PAGE / "files.json").write_text(json.dumps({f: f"spikes/mannequin/out/page/{f}" for f in files}, indent=1), encoding="utf-8")
print(len(files), "images;", sum((PAGE / f).stat().st_size for f in files) // 1024, "KB")
