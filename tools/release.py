#!/usr/bin/env python3
"""Publish a new version of Reel Studio to everyone who has it installed.

    1. bump app/VERSION (e.g. 2.1.0 -> 2.1.1)
    2. python3 tools/release.py "What changed, in a sentence or two"
    3. git add -A && git commit -m "Release 2.1.1" && git push

Every copy of the app checks latest.json every few hours (and when it opens),
downloads the zip, checks it against the sha256 below and installs it on the
next restart. Nobody needs to reinstall.
"""
import hashlib
import json
import os
import sys
import time
import zipfile

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
APP = os.path.join(ROOT, "app")
SKIP_DIRS = {"__pycache__", ".DS_Store"}
SKIP_FILES = {".DS_Store"}
FIXED_TIME = (2024, 1, 1, 0, 0, 0)  # same files -> same zip -> same checksum


def build_zip(src, out):
    files = []
    for d, dirs, names in os.walk(src):
        dirs[:] = sorted(x for x in dirs if x not in SKIP_DIRS)
        for n in sorted(names):
            if n in SKIP_FILES or n.endswith((".pyc", ".partial")):
                continue
            files.append(os.path.join(d, n))
    tmp = out + ".tmp"
    with zipfile.ZipFile(tmp, "w", zipfile.ZIP_DEFLATED, compresslevel=9) as z:
        for p in files:
            rel = os.path.relpath(p, src).replace(os.sep, "/")
            info = zipfile.ZipInfo(rel, FIXED_TIME)
            info.compress_type = zipfile.ZIP_DEFLATED
            mode = 0o755 if os.access(p, os.X_OK) else 0o644
            info.external_attr = (0o100000 | mode) << 16
            with open(p, "rb") as f:
                z.writestr(info, f.read())
    os.replace(tmp, out)


def sha256(p):
    h = hashlib.sha256()
    with open(p, "rb") as f:
        for chunk in iter(lambda: f.read(1 << 20), b""):
            h.update(chunk)
    return h.hexdigest()


def main():
    notes = " ".join(sys.argv[1:]).strip()
    if not notes:
        sys.exit('usage: tools/release.py "what changed"')
    version = open(os.path.join(APP, "VERSION")).read().strip()
    latest_path = os.path.join(ROOT, "latest.json")
    if os.path.exists(latest_path):
        prev = json.load(open(latest_path)).get("version", "0")
        if tuple(map(int, version.split("."))) <= tuple(map(int, prev.split("."))):
            sys.exit(f"app/VERSION is {version} but {prev} is already published. Bump it first.")
    os.makedirs(os.path.join(ROOT, "releases"), exist_ok=True)
    rel = f"releases/app-{version}.zip"
    out = os.path.join(ROOT, rel)
    build_zip(APP, out)
    info = {
        "version": version,
        "url": rel,                      # relative to latest.json
        "sha256": sha256(out),
        "size": os.path.getsize(out),
        "notes": notes,
        "published": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()),
    }
    with open(latest_path, "w") as f:
        json.dump(info, f, indent=2)
        f.write("\n")
    # keep a running history too
    log = os.path.join(ROOT, "CHANGELOG.md")
    old = open(log).read() if os.path.exists(log) else "# Changes\n"
    head, _, rest = old.partition("\n")
    with open(log, "w") as f:
        f.write(f"{head}\n\n## {version} ({info['published'][:10]})\n{notes}\n{rest}")
    print(json.dumps(info, indent=2))


if __name__ == "__main__":
    main()
