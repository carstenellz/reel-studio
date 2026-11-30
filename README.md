# Reel Studio

A Mac app that turns raw talking-to-camera clips into finished vertical reels: it cuts pauses, filler words and retakes, adds captions, zooms, a hook title, sound and music, and makes three cover options. Everything runs on the Mac itself. Nothing is uploaded anywhere.

It also builds vlogs from a voiceover plus clips, and Instagram carousels.

## Getting it

Download `Reel Studio.zip`, unzip it, and follow `READ ME FIRST.txt`. The first launch sets everything up (a few minutes, about 1 GB). After that it opens in a couple of seconds.

## Updates

Installed copies keep themselves up to date. Every few hours, and each time it opens, the app reads [`latest.json`](latest.json) from this repo. When there's a newer version it downloads it in the background, checks it, and shows a "Restart to update" button. If nobody's using the app, it installs the update by itself.

If an update doesn't start, the app goes back to the previous version automatically.

## Repo layout

| Path | What it is |
| --- | --- |
| `app/` | The app: Python server, video engine, and the browser UI in `app/static/` |
| `mac/` | The Mac wrapper: a tiny universal starter (`stub/`, so macOS never asks for Rosetta), the launcher script, `Info.plist`, icon, and `boot/boot.py`, which starts the newest installed version |
| `releases/` | One zip of `app/` per published version |
| `latest.json` | The version every installed copy checks for |
| `tools/release.py` | Publishes a new version |
| `tools/build_mac.py` | Builds `dist/Reel Studio.zip` to send to someone new |
| `plugin/` | The Claude plugin: learns your editing style from Reel Studio and your Instagram, edits clips your way, writes in your voice |

## Publishing an update

```sh
# 1. make the changes in app/
# 2. bump app/VERSION, e.g. 2.1.0 -> 2.1.1
python3 tools/release.py "One or two sentences about what changed"
git add -A && git commit -m "Release 2.1.1" && git push
```

That's all it takes. Installed copies pick it up within a few hours, or right away when someone clicks the version number in the app's header.

Changes in `mac/` (the launcher, `boot.py`) can't reach people through updates. Those need a fresh `Reel Studio.zip` from `tools/build_mac.py`.

## Credits

Fonts are under the SIL Open Font License (see `app/fonts/`). The person segmentation model is MediaPipe's selfie segmentation (Apache 2.0, see `app/models/`). Speech recognition uses [faster-whisper](https://github.com/SYSTRAN/faster-whisper), and video runs through [FFmpeg](https://ffmpeg.org).
