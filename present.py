"""Safe Cross-Platform Presentation Launcher for Smart Storage Guardian (PS-07).

Preserves live Supabase PostgreSQL + local SQLite fallback persistence by default on 0.0.0.0:8000.
Optional flags:
  --offline      Force local SQLite (`backend/smart_storage.db`) without touching Supabase.
  --fresh-demo   Run against an isolated temporary SQLite file (cleaned up on exit) without
                 modifying or deleting `backend/smart_storage.db` or Supabase data.
  --host         Bind host (default: 0.0.0.0 for LAN, phone, cloudflared, and local browser).
  --port         Bind port (default: 8000).
  --no-browser   Do not automatically open the browser after `/api/health` returns 200 OK.
"""

from __future__ import annotations

import argparse
import atexit
import os
import shutil
import sys
import tempfile
import threading
import time
import urllib.request
import webbrowser
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parent
WOKWI_PROJECT_URL = "https://wokwi.com/projects/484260741858934785"


def parse_args(argv: list[str] | None = None) -> argparse.Namespace:
    parser = argparse.ArgumentParser(
        description="Launch Smart Storage Guardian (PS-07) FastAPI + 3D Warehouse server safely."
    )
    parser.add_argument(
        "--host",
        default="0.0.0.0",
        help="Bind host (default: 0.0.0.0 so LAN, phones, and tunnels work).",
    )
    parser.add_argument(
        "--port",
        type=int,
        default=8000,
        help="Bind port (default: 8000).",
    )
    parser.add_argument(
        "--offline",
        action="store_true",
        help="Force local SQLite database without connecting to Supabase.",
    )
    parser.add_argument(
        "--fresh-demo",
        action="store_true",
        help="Use an isolated temporary SQLite file for a clean judge reset (never deletes real data).",
    )
    parser.add_argument(
        "--open-wokwi",
        action="store_true",
        help="Also open the public Wokwi ESP32 simulation tab on startup.",
    )
    parser.add_argument(
        "--no-browser",
        "--quiet",
        dest="no_browser",
        action="store_true",
        help="Do not open browser tabs automatically.",
    )
    return parser.parse_args(argv)


def configure_database_env(*, offline: bool, fresh_demo: bool) -> tuple[str, Path | None]:
    """Configure DATABASE_URL before importing `backend.main` so persistence rules are respected."""
    temp_dir: Path | None = None
    if fresh_demo:
        temp_dir = Path(tempfile.mkdtemp(prefix="ssg_fresh_demo_"))
        temp_db = (temp_dir / "fresh_demo.db").resolve()
        os.environ["DATABASE_URL"] = f"sqlite:///{temp_db.as_posix()}"
        mode_desc = f"Fresh isolated demo SQLite ({temp_db})"
    elif offline:
        local_db = (REPO_ROOT / "backend" / "smart_storage.db").resolve()
        os.environ["DATABASE_URL"] = f"sqlite:///{local_db.as_posix()}"
        mode_desc = f"Offline persistent local SQLite ({local_db})"
    else:
        mode_desc = "Default persistent DB (Supabase from backend/.env with automatic SQLite fallback)"
    return mode_desc, temp_dir


def _cleanup_temp_dir(temp_dir: Path | None) -> None:
    if temp_dir is not None and temp_dir.exists():
        shutil.rmtree(temp_dir, ignore_errors=True)


def _wait_for_health_and_open(url: str, *, open_wokwi: bool) -> None:
    health_url = f"{url.rstrip('/')}/api/health"
    deadline = time.monotonic() + 30.0
    while time.monotonic() < deadline:
        try:
            with urllib.request.urlopen(health_url, timeout=2.0) as resp:
                if resp.status == 200:
                    print(f"[Guardian] Health check 200 OK -> opening {url}", flush=True)
                    try:
                        webbrowser.open_new_tab(url)
                        if open_wokwi:
                            webbrowser.open_new_tab(WOKWI_PROJECT_URL)
                    except Exception as exc:
                        print(f"[Guardian] Open {url} manually in your browser ({exc}).", flush=True)
                    return
        except Exception:
            time.sleep(0.25)


def main(argv: list[str] | None = None) -> int:
    args = parse_args(argv)
    os.chdir(REPO_ROOT)
    if str(REPO_ROOT) not in sys.path:
        sys.path.insert(0, str(REPO_ROOT))

    mode_desc, temp_dir = configure_database_env(
        offline=bool(args.offline),
        fresh_demo=bool(args.fresh_demo),
    )
    if temp_dir is not None:
        atexit.register(_cleanup_temp_dir, temp_dir)

    local_url = f"http://127.0.0.1:{args.port}/"
    print("=" * 76, flush=True)
    print("  Smart Storage Guardian (PS-07) — Presentation & Live Demo Server", flush=True)
    print(f"  Bind Address : http://{args.host}:{args.port}  (Browser: {local_url})", flush=True)
    print(f"  DB Mode      : {mode_desc}", flush=True)
    print("  Stop Server  : Press Ctrl+C in this window", flush=True)
    print("=" * 76, flush=True)

    import uvicorn
    from backend.main import app

    if not args.no_browser:
        opener = threading.Thread(
            target=_wait_for_health_and_open,
            args=(local_url,),
            kwargs={"open_wokwi": bool(args.open_wokwi)},
            daemon=True,
        )
        opener.start()

    try:
        uvicorn.run(app, host=args.host, port=args.port, log_level="info")
    finally:
        try:
            app.state.db_engine.dispose()
        except Exception:
            pass
        _cleanup_temp_dir(temp_dir)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
