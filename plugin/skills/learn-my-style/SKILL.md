---
name: learn-my-style
description: Learns how the person edits their reels in Reel Studio and keeps a style profile that Reel Studio uses as its defaults. Use when they say "learn my style", "learn how I edit", "update my style", "what have you learned about my editing", "show my style profile", "you got my style wrong", "I never/always do X in my reels", or after they've edited a few reels.
---

# Learn my style

Build and maintain the person's **style profile**: a plain-language description of how they make reels, plus
the Reel Studio settings that follow from it. The profile is what makes every later edit and every piece of
writing sound like them, so it must be grounded in what they actually do, never in generic creator advice.

## Sources, strongest first

1. **Their edits in Reel Studio** (`get_learning_notes`). Each `editor` note compares what Reel Studio did by
   itself with what they changed:
   - `kept_back`: words Reel Studio cut that they restored, with the reason it cut them (`filler`, `retake`) and
     the words around it. Many kept-back fillers mean they like a more natural, conversational edit; kept-back
     retakes mean the retake detection is cutting lines they meant to repeat.
   - `cut_by_hand`: words they removed themselves, with context. Look for patterns: openings they always drop
     ("so", "okay so", "hey guys"), tangents, sign-offs.
   - `spelling`: what the recogniser heard and what they corrected it to. Names, brands and product words go
     into `custom_words`.
   - `settings_changed`: style switches made in the editor. A switch made repeatedly is a preference.
   - `hook_text`: titles they wrote. Study length, wording, capitalisation, punctuation, emoji.
   - `overlays`: the text and stickers they add: words used, style, colour, animation, where on screen, how long.
   - `trimmed_start` / `trimmed_end`: how much they cut off the ends.
   Other notes: `settings` (defaults they changed on the main screen), `downloaded` (which cover they picked:
   cover 1 = their own hook look on the best frame, 2 and 3 = the other hook looks, 4 = no title, 5 = their look
   on another frame; `own` = one they made or uploaded), `added_to_photos` (they were happy enough to post it).
2. **Their Instagram profile**, if they want it: use the study-my-instagram skill, which reports what their posted
   reels look like and how their captions read.
3. **What they tell you.** A direct statement ("I never use emojis") beats any pattern.

## Workflow

1. Call `reel_studio_status`. If there are fewer than about 3 `editor` notes, say so plainly: the profile will be
   rough until they've edited a few reels in Reel Studio's editor, and offer to study their Instagram meanwhile.
2. Read `get_style_profile` (the current one, if any) and `get_learning_notes` (use a high limit, e.g. 1000).
3. Optionally look at a couple of their recent finished reels with `get_reel` and `view_reel` to see the result.
4. Work out what's consistent. Count, don't guess: "kept 9 of 11 auto-cut 'like's" is evidence; one instance is
   not a pattern. Note how confident each point is.
5. Write the updated profile using the template in `references/profile-template.md`. Keep everything from the
   old profile that is still true; change what the new evidence contradicts; drop nothing they told you directly
   unless they've changed their mind.
6. Show them a short summary of what changed (not the whole profile unless they ask), in plain words:
   "You keep most 'like's, so I'll stop cutting them" rather than "remove_fillers=false". Ask if anything is off.
7. Only after they agree, call `save_style_profile` with the full notes, the settings that follow from it (see
   `references/settings.md`), and a one-line `why`. Saved settings become Reel Studio's defaults immediately.

## When they correct you

If they say something about their style ("I hate the bouncy text", "my name is spelled Kaylee"), update the
profile right away: read it, change that point (marked as told directly), show the one-line change, save it.

## Showing the profile

For "what have you learned" or "show my style": summarise the profile in a few short paragraphs in their terms,
with how sure you are about each part and what would make it better (e.g. "edit a few more reels with text on
them"). Offer to change anything.

## Rules

- Never invent preferences to fill the template. "Not enough to tell yet" is a fine answer.
- Never change their music, folders, handle or watch-folder settings.
- Settings must use the exact values in `references/settings.md`.
