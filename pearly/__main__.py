"""Start PEARLY:  python -m pearly   (the installer's shortcut does this for you)."""
import os
import sys
import threading
import webbrowser

import uvicorn

from . import config, db, pipeline, promo_staff, settings_files

PORT = int(os.environ.get("PEARLY_PORT", "8765"))


def main():
    if sys.stdout is None or sys.stderr is None:          # started without a console window (pythonw)
        config.DATA.mkdir(parents=True, exist_ok=True)
        log = open(config.DATA / "pearly.log", "a", encoding="utf-8", buffering=1)
        sys.stdout = sys.stderr = log
    db.init()
    promo_staff.init()
    settings_files.create_defaults()
    settings_files.upgrade_files()
    cfg = config.load()
    config.save(cfg)
    threading.Thread(target=pipeline.auto_loop, daemon=True).start()
    if "--no-browser" not in sys.argv:
        threading.Timer(2.0, lambda: webbrowser.open(f"http://localhost:{PORT}")).start()
    host = "0.0.0.0" if cfg.get("allow_network") else "127.0.0.1"
    print(f"\n  PEARLY {config.VERSION} is running on http://localhost:{PORT}"
          + (" (also open to other office PCs)" if host == "0.0.0.0" else "") +
          "\n  Keep this window open. Close it to stop PEARLY.\n")
    from .web import app
    uvicorn.run(app, host=host, port=PORT, log_level="warning")


if __name__ == "__main__":
    main()
