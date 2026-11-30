# Reel Studio settings reference

Pass these in `settings` (make_reel, update_reel, save_style_profile). Anything else is ignored.

| Key | Values | What it does |
| --- | --- | --- |
| cut | off, natural, tight, snappy | How hard pauses are cut. natural keeps a little breathing room; tight cuts every pause between sentences (default); snappy goes word to word with no gaps. |
| remove_fillers | true/false | Cut "um", "uh", "like" (as filler) etc. |
| remove_breaths | true/false | Turn breathing and room noise between words right down. |
| remove_retakes | true/false | When a line is said twice, keep only the last take. |
| max_length | seconds, 0 = no limit | Target length. If the edit is longer, cutting gets tighter automatically. |
| caption_style | pop, clean, boxed, none | pop = 3-word bursts that pop in; clean = longer calm lines; boxed = words on a coloured box; none = no captions. |
| caption_font | Montserrat, Anton, Archivo Black, DM Sans, Instrument Serif, Instrument Serif Italic, Playfair Display | |
| caption_size | s, m, l | |
| caption_position | lower, middle, upper | |
| accent | #RRGGBB | Highlight colour for the spoken word, boxes and emphasis. |
| emphasis | off, words, emoji | Make key words bigger; "emoji" also adds a matching emoji. |
| look | none, natural, warm, bright, moody, golden | Colour grade. |
| zoom | true/false | Punch-in zooms at cuts. |
| sounds | true/false | Whoosh on zooms, pop on key words. |
| denoise | true/false | Clean up background hiss. |
| face_follow | true/false | Keep the face centred when cropping sideways video to vertical. |
| frame | crop, blur | Sideways video: crop to fill, or fit with blurred sides. |
| hook_style | behind, box, bold | Hook title look: behind = big serif tucked behind the head; box = bold text on a box; bold = huge caption-style text. |
| hook_font | Instrument Serif, Instrument Serif Italic, Playfair Display | Font for the "behind" hook. |
| music_volume | 0-1 | Background music level (music itself is chosen in the app). |
| quality | standard, high | |
| custom_words | text | Names and words the speech recogniser should spell right (comma separated). Learn these from spelling fixes. |

Per reel only (not defaults): `hook_text` (the title for the first ~3 seconds; empty = none).

Overlays (text & stickers) are per reel: see the make_reel tool's description for fields. Positions use the
1080x1920 frame: x 0-1 across, y 0-1 down. Instagram covers the top ~12%, the bottom ~20% and a strip down the
right side from 45% down, so keep y between 0.13 and 0.78 and x below 0.85.
