# Reel Studio plugin for Claude

Connects Claude to the Reel Studio Mac app, so Claude can learn how you edit your reels and do it for you.

## What it does

- **Learn my style**: reads the choices you make in Reel Studio's editor (words you put back or cut, text and
  stickers you add, styles you pick, covers you choose) and writes a style profile in plain words. The profile
  becomes Reel Studio's defaults. Ask "what have you learned?" any time, and correct it ("I never use emojis").
- **Study my Instagram**: looks through your own posted reels and captions in your browser (look only, it never
  likes, comments or posts) and adds what it sees to your profile.
- **Edit like me**: give it a clip (or several) and it edits a reel your way, writes the hook and on-screen text,
  checks the result frame by frame, and writes your Instagram caption.
- **Write in my voice**: hooks, on-screen text and captions that sound like you.

The more reels you edit in Reel Studio, the better it gets.

## Needs

- Reel Studio 2.5.0 or newer, installed and set up on this Mac (it updates itself).
- The Claude desktop app with this plugin installed.
- For studying Instagram: a browser Claude can use (Claude in Chrome, or the Claude app's built-in browser), signed
  in to your Instagram.

## Privacy

Everything Reel Studio records for learning stays in `~/Library/Application Support/Reel Studio/` on your Mac
(`learning.jsonl` and `style_profile.json`). Claude reads it only when you use these skills, through your own
Claude account. Delete those two files to start over.

## Parts

- `server/`: a small local MCP server (Python, standard library only) that talks to the Reel Studio app on
  127.0.0.1.
- `skills/`: learn-my-style, study-my-instagram, edit-like-me, write-in-my-voice.
