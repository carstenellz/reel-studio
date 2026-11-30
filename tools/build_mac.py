#!/usr/bin/env python3
"""Build the full "Reel Studio.zip" to send to a new person (dist/Reel Studio.zip).

People who already have the app don't need this: they update by themselves.
"""
import os
import shutil
import subprocess
import sys

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
DIST = os.path.join(ROOT, "dist")


def main():
    version = open(os.path.join(ROOT, "app", "VERSION")).read().strip()
    stage = os.path.join(DIST, "stage", "Reel Studio")
    shutil.rmtree(os.path.join(DIST, "stage"), ignore_errors=True)
    app = os.path.join(stage, "Reel Studio.app", "Contents")
    os.makedirs(os.path.join(app, "MacOS"))
    os.makedirs(os.path.join(app, "Resources"))
    # a tiny native (universal) program starts launcher.sh, so macOS never asks for Rosetta
    shutil.copy(os.path.join(ROOT, "mac", "stub", "Reel Studio"), os.path.join(app, "MacOS", "Reel Studio"))
    shutil.copy(os.path.join(ROOT, "mac", "launcher.sh"), os.path.join(app, "MacOS", "launcher.sh"))
    for f in ("Reel Studio", "launcher.sh"):
        os.chmod(os.path.join(app, "MacOS", f), 0o755)
    plist = open(os.path.join(ROOT, "mac", "Info.plist")).read()
    import re
    plist = re.sub(r"(<key>CFBundle(?:Short)?Version(?:String)?</key><string>)[^<]*", rf"\g<1>{version}", plist)
    open(os.path.join(app, "Info.plist"), "w").write(plist)
    shutil.copy(os.path.join(ROOT, "mac", "AppIcon.icns"), os.path.join(app, "Resources"))
    ignore = shutil.ignore_patterns("__pycache__", "*.pyc", ".DS_Store")
    shutil.copytree(os.path.join(ROOT, "mac", "boot"), os.path.join(app, "Resources", "boot"), ignore=ignore)
    shutil.copytree(os.path.join(ROOT, "app"), os.path.join(app, "Resources", "app"), ignore=ignore)
    os.chmod(os.path.join(app, "Resources", "app", "install.sh"), 0o755)
    shutil.copy(os.path.join(ROOT, "READ ME FIRST.txt"), stage)
    out = os.path.join(DIST, "Reel Studio.zip")
    if os.path.exists(out):
        os.remove(out)
    subprocess.check_call(["zip", "-qry", "-X", out, "Reel Studio"], cwd=os.path.dirname(stage))
    print(f"built {out} ({version}, {os.path.getsize(out) / 1e6:.1f} MB)")
    if "--keep" not in sys.argv:
        shutil.rmtree(os.path.join(DIST, "stage"))


if __name__ == "__main__":
    main()
