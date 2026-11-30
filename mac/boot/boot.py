"""Reel Studio supervisor.

Starts the newest working copy of the app: either the one bundled inside
Reel Studio.app or an update downloaded to
~/Library/Application Support/Reel Studio/versions/<version>/.

- The app exits with code 75 to ask for a restart (after an update is ready);
  this picks the newest version again and starts it.
- If a downloaded version crashes straight away it is marked bad and the
  previous one is used instead, so a broken update can never lock anyone out.

This file is never updated itself, so keep it small and boring.
"""
import os
import subprocess
import sys
import time

RESTART = 75
BAD_IF_DIES_WITHIN = 25  # seconds

BUNDLED = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "app")
SUPPORT = os.environ.get("REELSTUDIO_HOME") or os.path.expanduser("~/Library/Application Support/Reel Studio")
VERSIONS = os.path.join(SUPPORT, "versions")


def vtuple(v):
    try:
        return tuple(int(x) for x in v.strip().split("."))
    except Exception:
        return ()


def read_version(d):
    try:
        with open(os.path.join(d, "VERSION")) as f:
            return f.read().strip()
    except OSError:
        return ""


def candidates():
    out = []
    v = read_version(BUNDLED)
    if vtuple(v):
        out.append((vtuple(v), 1, v, BUNDLED))  # 1: bundled wins a tie
    try:
        names = os.listdir(VERSIONS)
    except OSError:
        names = []
    for name in names:
        d = os.path.join(VERSIONS, name)
        if "." not in name or name.endswith((".partial", ".bad", ".old")) or not os.path.isdir(d):
            continue
        if os.path.exists(os.path.join(d, ".bad")) or not os.path.isfile(os.path.join(d, "server.py")):
            continue
        v = read_version(d)
        if v != name or not vtuple(v):
            continue
        out.append((vtuple(v), 0, v, d))
    out.sort(reverse=True)
    return out


def best():
    c = candidates()
    return (c[0][2], c[0][3]) if c else ("", BUNDLED)


def log(msg):
    print(f"[boot {time.strftime('%H:%M:%S')}] {msg}", flush=True)


def main():
    if len(sys.argv) > 2 and sys.argv[1] == "--newer-than":
        # used by the launcher: exit 0 if a newer version than the running one is on disk
        version, _ = best()
        sys.exit(0 if vtuple(version) > vtuple(sys.argv[2]) else 1)
    if len(sys.argv) > 1 and sys.argv[1] == "--best":
        print(best()[0])
        return

    want_open = "--open" in sys.argv
    quick_crashes = 0
    while True:
        version, d = best()
        log(f"starting {version} from {d}")
        args = [sys.executable, os.path.join(d, "server.py")]
        if want_open:
            args.append("--open")
        env = dict(os.environ, REELSTUDIO_HOME=SUPPORT, REELSTUDIO_BOOT="1")
        started = time.time()
        try:
            code = subprocess.call(args, cwd=d, env=env)
        except KeyboardInterrupt:
            return
        lived = time.time() - started
        log(f"{version} exited with {code} after {lived:.0f}s")
        if lived > 3:
            want_open = False  # it had time to open the browser already
        if code == RESTART:
            quick_crashes = 0
            continue
        if code == 0 or code < 0:  # quit normally, or was killed
            return
        if d != BUNDLED and lived < BAD_IF_DIES_WITHIN:
            log(f"marking {version} as bad, falling back")
            try:
                with open(os.path.join(d, ".bad"), "w") as f:
                    f.write(time.ctime())
            except OSError:
                return
            continue
        quick_crashes += 1
        if lived < BAD_IF_DIES_WITHIN or quick_crashes >= 3:
            return  # the bundled copy itself won't start; don't loop
        # a crash after running fine for a while: start it again once more


if __name__ == "__main__":
    main()
