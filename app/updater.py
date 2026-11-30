"""Checks for new versions of Reel Studio and downloads them in the background.

A release is a zip of the app folder plus a small latest.json:
    {"version": "2.1.1", "url": "releases/app-2.1.1.zip", "sha256": "...", "notes": "..."}
Downloads go to <support>/versions/<version>/; the supervisor (boot.py) starts
the newest one the next time the app restarts.
"""
import hashlib
import json
import os
import shutil
import subprocess
import sys
import threading
import time
import urllib.parse
import zipfile

UPDATE_URL = os.environ.get(
    "REELSTUDIO_UPDATE_URL",
    "https://raw.githubusercontent.com/carstenellz/reel-studio/main/latest.json")
CHECK_EVERY = 6 * 3600


def vtuple(v):
    try:
        return tuple(int(x) for x in str(v).strip().split("."))
    except Exception:
        return ()


class Updater:
    def __init__(self, home, here, version, log=print):
        self.home = home
        self.here = here                  # folder the running app came from
        self.version = version
        self.versions = os.path.join(home, "versions")
        self.log = log
        self.lock = threading.Lock()
        self.state = "idle"               # idle checking downloading installing ready current error
        self.latest = None
        self.ready_version = None
        self.notes = ""
        self.error = ""
        self.progress = 0.0
        self.checked_at = 0
        self.managed = os.environ.get("REELSTUDIO_BOOT") == "1"  # started by boot.py, so it can restart
        os.makedirs(self.versions, exist_ok=True)
        self._notice_bad()

    # ------------------------------------------------------------ public

    def status(self):
        return dict(state=self.state, current=self.version, latest=self.latest,
                    ready=self.ready_version, notes=self.notes, error=self.error,
                    progress=round(self.progress, 3), checked_at=self.checked_at,
                    can_restart=self.managed)

    def start(self, first_delay=20):
        def loop():
            time.sleep(first_delay)
            while True:
                self.check()
                time.sleep(CHECK_EVERY)
        threading.Thread(target=loop, daemon=True).start()

    def check_async(self):
        threading.Thread(target=self.check, daemon=True).start()

    def check(self):
        if not self.lock.acquire(blocking=False):
            return  # already running
        try:
            self._check()
        except Exception as e:  # never let an update problem hurt the app
            self.state, self.error = "error", self._friendly(e)
            self.log(f"update check failed: {e}")
        finally:
            self.checked_at = time.time()
            self.lock.release()

    # ------------------------------------------------------------ steps

    def _check(self):
        self.state, self.error = "checking", ""
        info = json.loads(self._fetch(UPDATE_URL + ("&" if "?" in UPDATE_URL else "?") + f"t={int(time.time())}", 30))
        latest = str(info.get("version", "")).strip()
        if not vtuple(latest):
            raise ValueError("bad latest.json")
        self.latest = latest
        if vtuple(latest) <= vtuple(self.version):
            self.state = "current"
            self.cleanup()
            return
        if self.ready_version == latest:
            self.state = "ready"
            return
        dest = os.path.join(self.versions, latest)
        if os.path.exists(os.path.join(dest, ".bad")):
            self.state = "error"
            self.error = f"Version {latest} didn't start on this Mac, so Reel Studio is staying on {self.version}."
            return
        if os.path.isfile(os.path.join(dest, "server.py")):
            self._mark_ready(latest, info)  # downloaded earlier, never started
            return
        self._download_and_install(latest, info, dest)

    def _download_and_install(self, latest, info, dest):
        url = urllib.parse.urljoin(UPDATE_URL, info["url"])
        want_sha = str(info.get("sha256", "")).lower()
        if len(want_sha) != 64:
            raise ValueError("latest.json has no sha256")
        tmpzip = os.path.join(self.versions, f"{latest}.zip.partial")
        partial = dest + ".partial"
        shutil.rmtree(partial, ignore_errors=True)

        self.state, self.progress = "downloading", 0.0
        self.log(f"downloading update {latest} from {url}")
        self._download(url, tmpzip, int(info.get("size") or 0))
        h = hashlib.sha256()
        with open(tmpzip, "rb") as f:
            for chunk in iter(lambda: f.read(1 << 20), b""):
                h.update(chunk)
        if h.hexdigest() != want_sha:
            os.remove(tmpzip)
            raise ValueError("The update download was damaged, so it wasn't installed. Reel Studio will try again later.")

        self.state = "installing"
        self._safe_extract(tmpzip, partial)
        os.remove(tmpzip)
        # releases may put everything in an app/ folder
        root = partial
        if not os.path.isfile(os.path.join(root, "server.py")) and os.path.isfile(os.path.join(root, "app", "server.py")):
            root = os.path.join(partial, "app")
        with open(os.path.join(root, "VERSION")) as f:
            if f.read().strip() != latest:
                raise ValueError("the download has the wrong version inside")
        for need in ("server.py", "engine.py", "static/index.html", "requirements.txt"):
            if not os.path.isfile(os.path.join(root, need)):
                raise ValueError(f"the download is missing {need}")

        self._install_requirements(root)

        if root != partial:
            moved = partial + ".app"
            os.rename(root, moved)
            shutil.rmtree(partial)
            os.rename(moved, partial)
        shutil.rmtree(dest, ignore_errors=True)
        os.rename(partial, dest)
        self._mark_ready(latest, info)

    def _install_requirements(self, root):
        new = os.path.join(root, "requirements.txt")
        old = os.path.join(self.here, "requirements.txt")
        try:
            if open(new).read() == open(old).read():
                return
        except OSError:
            pass
        uv = os.path.join(self.home, "bin", "uv")
        self.log("update needs new packages, installing")
        if os.path.exists(uv):
            cmd = [uv, "pip", "install", "--no-build", "--python", sys.executable, "-r", new]
        else:
            cmd = [sys.executable, "-m", "pip", "install", "--only-binary", ":all:", "-r", new]
        env = dict(os.environ, UV_CACHE_DIR=os.path.join(self.home, "cache"), UV_NO_PROGRESS="1",
                   UV_PYTHON_INSTALL_DIR=os.path.join(self.home, "python"))
        r = subprocess.run(cmd, capture_output=True, text=True, env=env, timeout=1800)
        self.log((r.stdout + r.stderr)[-3000:])
        shutil.rmtree(os.path.join(self.home, "cache"), ignore_errors=True)
        if r.returncode != 0:
            raise RuntimeError("Couldn't install the tools this update needs. Reel Studio will try again later.")

    def _mark_ready(self, latest, info):
        self.ready_version = latest
        self.notes = str(info.get("notes", ""))[:2000]
        self.state = "ready"
        self.progress = 1.0
        self.log(f"update {latest} is ready")

    # ------------------------------------------------------------ helpers

    def _fetch(self, url, timeout):
        if url.startswith("file://"):
            with open(urllib.parse.urlparse(url).path) as f:
                return f.read()
        # curl uses the Mac's own certificates, which python.org builds don't always find
        r = subprocess.run(["curl", "-fsSL", "--max-time", str(timeout), url], capture_output=True)
        if r.returncode != 0:
            raise ConnectionError(r.stderr.decode(errors="replace").strip() or f"curl exit {r.returncode}")
        return r.stdout.decode("utf-8")

    def _download(self, url, out, size):
        if url.startswith("file://"):
            shutil.copy(urllib.parse.urlparse(url).path, out)
            return
        p = subprocess.Popen(["curl", "-fsSL", "--retry", "3", "--max-time", "1800", "-o", out, url],
                             stderr=subprocess.PIPE)
        while p.poll() is None:
            time.sleep(0.5)
            if size:
                try:
                    self.progress = min(0.99, os.path.getsize(out) / size)
                except OSError:
                    pass
        if p.returncode != 0:
            try:
                os.remove(out)
            except OSError:
                pass
            raise ConnectionError(p.stderr.read().decode(errors="replace").strip() or "download failed")

    @staticmethod
    def _safe_extract(zpath, dest):
        os.makedirs(dest)
        base = os.path.realpath(dest)
        with zipfile.ZipFile(zpath) as z:
            for m in z.infolist():
                name = m.filename
                if name.startswith(("/", "\\")) or ".." in name.replace("\\", "/").split("/") or ":" in name:
                    raise ValueError(f"unsafe path in update: {name}")
                target = os.path.realpath(os.path.join(dest, name))
                if target != base and not target.startswith(base + os.sep):
                    raise ValueError(f"unsafe path in update: {name}")
                if (m.external_attr >> 16) & 0o170000 == 0o120000:
                    raise ValueError("symlinks aren't allowed in updates")
                z.extract(m, dest)
                mode = (m.external_attr >> 16) & 0o777
                if mode and not m.is_dir():
                    os.chmod(target, mode | 0o600)

    def _notice_bad(self):
        try:
            for name in os.listdir(self.versions):
                if os.path.exists(os.path.join(self.versions, name, ".bad")) and vtuple(name) > vtuple(self.version):
                    self.state = "error"
                    self.error = f"Version {name} didn't start on this Mac, so Reel Studio is staying on {self.version}."
        except OSError:
            pass

    def cleanup(self):
        """Remove downloaded versions older than the one running (and leftovers)."""
        try:
            names = os.listdir(self.versions)
        except OSError:
            return
        for name in names:
            p = os.path.join(self.versions, name)
            if os.path.realpath(p) == os.path.realpath(self.here):
                continue
            stale = name.endswith(".partial")  # only called from check(), so nothing is downloading
            old = vtuple(name) and vtuple(name) < vtuple(self.version)
            if stale or old:
                if os.path.isdir(p):
                    shutil.rmtree(p, ignore_errors=True)
                else:
                    try:
                        os.remove(p)
                    except OSError:
                        pass

    @staticmethod
    def _friendly(e):
        s = str(e)
        if isinstance(e, ConnectionError) or "resolve host" in s or "timed out" in s:
            return "Couldn't reach the update server. Reel Studio will try again later."
        return s[:300]
