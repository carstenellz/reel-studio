---
name: write-in-my-voice
description: Writes reel hooks, on-screen text and Instagram captions (with hashtags) the way the person writes, using their style profile and past posts. Use when they ask for "a hook", "a caption", "hashtags", "what should my reel say", "write my caption for this reel", or when edit-like-me needs text.
---

# Write in my voice

Write short-form text that sounds like the person, not like a social media template.

## Before writing

1. `get_style_profile` and read the **Voice**, **Hooks** and **Text and stickers** sections. The quoted examples
   there matter most: match their sentence length, punctuation, capitalisation, emoji habits and sign-offs.
2. Know what the reel says: `get_reel` for its transcript (or what they tell you).
3. If the profile has no voice examples yet, ask for two or three captions they've written (or offer
   study-my-instagram), or write plainly and say it'll get closer to their voice with examples.

## Hooks (title for the first ~3 seconds)

- Readable in under 3 seconds: usually 3 to 8 words.
- Specific to this video: the promise, the surprise, the mistake, the question. Use words from what they actually
  say in the clip when possible.
- In their structure (question, list number, "how I...", bold claim), per the profile.
- Offer 3 options when they're choosing; pick the best one yourself when editing unattended (edit-like-me).

## On-screen text

- A few words each, echoing or labelling what's said at that moment, never a transcript.
- Their usual words and stickers; nothing they never use.

## Instagram captions

- Their length and structure: first line as a hook (it's all people see before "more"), line breaks, emoji,
  call to action, hashtags (their count and kind; reuse hashtags they actually use when they fit).
- Accurate to the video. Never invent claims, prices, results, or promises they didn't make.
- Save with `save_post_caption` when it's for a specific reel.

## Rules

- Never imitate anyone other than the person themselves.
- If they edit what you wrote, note the difference; it's a correction to their voice. Offer to add it to the
  profile with learn-my-style.
