---
name: edit-like-me
description: Edits a video into a finished reel in Reel Studio the way the person would, using their style profile, then writes the hook, on-screen text and caption in their voice and checks the result. Use when they say "edit this like I do", "make a reel from this clip", "edit my video", "turn these clips into a reel", or attach or point to a video file.
---

# Edit like me

Turn a clip (or several clips) into a reel that looks like the person made it, then check it with your own eyes
before handing it over.

## Workflow

1. `reel_studio_status`, then `get_style_profile`. If there's no profile yet, say you'll use Reel Studio's
   defaults this time and suggest learn-my-style afterwards.
2. Find the video. It must be a file on their Mac: a path they give, or one in a folder they've connected.
   Several clips → pass them all in `paths`, in the order they filmed (usually filename order); they're joined
   into one reel.
3. Start the edit with `make_reel`. Don't pass settings the profile already set as defaults; only pass what this
   reel needs differently. Leave `hook_text` out for now (you'll write it once you know what was said).
4. `wait_for_reel`. Then `get_reel` to read the transcript and what was cut.
5. Write, in their voice (follow write-in-my-voice and the profile's Voice section):
   - **Hook** (title for the first seconds): what makes someone stop scrolling for this specific video. Match
     their hook length and structure.
   - **Text and stickers**, only as much as they typically use (none is fine if that's their style): key point
     callouts, a list number, a "wait for it", an emoji sticker where they'd use one. Pin each to the moment it's
     said using the word timings (`get_reel` with `timings: true`; `at` is in seconds of the original clip).
     Keep y between 0.13 and 0.78 and x below 0.85 so Instagram doesn't cover them.
   - **Cuts**: if the transcript shows something they always cut (from the profile) that's still in, cut it with
     `edits` (word numbers from get_reel's order). Keep anything they usually keep.
6. Apply with `update_reel` (hook_text, overlays, edits), then `wait_for_reel` again.
7. Check it: `view_reel` with times around the hook, each text overlay and the ending. Look for text over faces,
   text hidden behind captions, typos, a hook that's too long to read in 3 seconds, overlays outside the safe area.
   Fix and re-render if needed (at most twice; then tell them what's left).
8. Write the Instagram caption (write-in-my-voice) and save it with `save_post_caption`.
9. Hand over: one or two sentences on what you did and why it fits their style, the hook and caption you wrote,
   and that it's in Reel Studio (Edit to tweak, Add to Photos to send it to their phone). Offer `open_reel_studio`.

## Notes

- Editing takes a minute or two per minute of video. Tell them it's working; don't go silent.
- If anything they change afterwards in the editor differs from what you did, that's exactly what learn-my-style
  learns from, so suggest running it once in a while.
- Settings and values: `references/settings.md`.
