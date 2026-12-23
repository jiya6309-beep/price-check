"""PEARLY launcher (installed at C:\\ProgramData\\PEARLY\\launcher.py, started by the PEARLY shortcut).

- runs the version named in app\\current.txt with the bundled Python
- PEARLY exits with code 3 after installing an update or going back: the launcher starts it again
- if a new version crashes twice within a minute of starting, the launcher goes back to the previous one
"""
import os
import subprocess
import time
from datetime import datetime
from pathlib import Path

ROOT = Path(__file__).resolve().parent
APP, DATA = ROOT / "app", ROOT / "data"
PY = ROOT / "python" / "pythonw.exe"      # no black console window
RESTART = 3


def log(msg):
    DATA.mkdir(parents=True, exist_ok=True)
    with open(DATA / "launcher.log", "a", encoding="utf-8") as f:
        f.write(f"{datetime.now():%Y-%m-%d %H:%M:%S} {msg}\n")


def current():
    return (APP / "current.txt").read_text().strip()


def go_back():
    prev = APP / "previous.txt"
    if prev.exists() and (APP / prev.read_text().strip() / "pearly").exists():
        cur = current()
        (APP / "current.txt").write_text(prev.read_text().strip())
        prev.write_text(cur)
        log(f"went back from {cur} to {current()} after repeated crashes")
        return True
    return False


def main():
    env = dict(os.environ, PEARLY_DATA=str(DATA))
    crashes, first = 0, True
    while True:
        ver = current()
        log(f"starting {ver}")
        t = time.time()
        args = [str(PY), "-m", "pearly"] + ([] if first else ["--no-browser"])
        code = subprocess.call(args, cwd=str(APP / ver), env=env)
        first = False
        if code == RESTART:
            crashes = 0
            continue
        if code == 0:
            log("stopped")
            return
        log(f"{ver} exited with code {code}")
        crashes = crashes + 1 if time.time() - t < 60 else 1
        if crashes >= 2:
            if not go_back():
                log("cannot go back; stopping")
                return
            crashes = 0
        time.sleep(5)


if __name__ == "__main__":
    main()
