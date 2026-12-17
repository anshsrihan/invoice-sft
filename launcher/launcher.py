"""Core launcher logic, preflight checks, rotating logs, and applet state machine."""

from __future__ import annotations

import fcntl
import json
import logging
import os
import socket
import sqlite3
import subprocess
import sys
import time
import urllib.error
import urllib.request
from datetime import datetime, timezone
from logging.handlers import RotatingFileHandler
from pathlib import Path
from typing import Any, Callable


STATE_STOPPED = "Stopped"
STATE_STARTING = "Starting"
STATE_RUNNING = "Running"
STATE_PROBLEM = "Problem"

LOG_DIR = Path.home() / "Library" / "Logs" / "InvoiceStudio"
LOG_FILE = LOG_DIR / "launcher.log"
SERVER_LOG_FILE = LOG_DIR / "server.log"
APP_SUPPORT_DIR = Path.home() / "Library" / "Application Support" / "InvoiceStudio"
LOCK_FILE = APP_SUPPORT_DIR / "applet.lock"
PREFS_FILE = APP_SUPPORT_DIR / "prefs.json"


def setup_logging() -> logging.Logger:
    LOG_DIR.mkdir(parents=True, exist_ok=True)
    logger = logging.getLogger("invoice_launcher")
    logger.setLevel(logging.INFO)
    if not logger.handlers:
        handler = RotatingFileHandler(LOG_FILE, maxBytes=1_048_576, backupCount=5, encoding="utf-8")
        handler.setFormatter(logging.Formatter("%(asctime)s [%(levelname)s] %(message)s"))
        logger.addHandler(handler)
    return logger


def open_folder(path: Path) -> None:
    path.mkdir(parents=True, exist_ok=True)
    subprocess.run(["open", str(path)], check=False)


def open_log_folder() -> None:
    open_folder(LOG_DIR)


def acquire_instance_lock(lock_path: Path = LOCK_FILE) -> Any | None:
    """Acquire a non-blocking exclusive file lock so only one applet runs at a time."""
    lock_path.parent.mkdir(parents=True, exist_ok=True)
    handle = open(lock_path, "w", encoding="utf-8")
    try:
        fcntl.flock(handle.fileno(), fcntl.LOCK_EX | fcntl.LOCK_NB)
        handle.write(str(os.getpid()))
        handle.flush()
        return handle
    except OSError:
        handle.close()
        return None


def release_instance_lock(handle: Any | None) -> None:
    if handle is None:
        return
    try:
        fcntl.flock(handle.fileno(), fcntl.LOCK_UN)
    except OSError:
        pass
    try:
        handle.close()
    except OSError:
        pass


def load_prefs(prefs_path: Path = PREFS_FILE) -> dict[str, Any]:
    defaults: dict[str, Any] = {"auto_start": True}
    if not prefs_path.is_file():
        return defaults
    try:
        data = json.loads(prefs_path.read_text(encoding="utf-8"))
        if isinstance(data, dict):
            return {**defaults, **data}
    except (OSError, json.JSONDecodeError):
        pass
    return defaults


def save_prefs(prefs: dict[str, Any], prefs_path: Path = PREFS_FILE) -> None:
    prefs_path.parent.mkdir(parents=True, exist_ok=True)
    prefs_path.write_text(json.dumps(prefs, indent=2), encoding="utf-8")


def load_config(config_path: Path) -> dict[str, Any]:
    if not config_path.is_file():
        raise FileNotFoundError(f"Launcher configuration file is missing:\n{config_path}")
    data = json.loads(config_path.read_text(encoding="utf-8"))
    if not data.get("project_dir"):
        raise ValueError("Launcher config.json is missing 'project_dir'.")
    return data


def is_port_open(host: str, port: int) -> bool:
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as sock:
        sock.settimeout(1.0)
        return sock.connect_ex((host, port)) == 0


def is_invoice_studio_responding(port: int) -> bool:
    url = f"http://127.0.0.1:{port}/_heartbeat"
    try:
        with urllib.request.urlopen(url, timeout=1.5) as resp:
            return resp.status in (200, 204)
    except (urllib.error.URLError, TimeoutError, OSError):
        return False


def open_browser(port: int) -> None:
    subprocess.run(["open", f"http://127.0.0.1:{port}/"], check=False)


def check_db_not_locked(db_path: Path) -> None:
    if not db_path.is_file():
        return
    conn = sqlite3.connect(str(db_path), timeout=1.0)
    try:
        conn.execute("PRAGMA busy_timeout = 500;")
        conn.execute("BEGIN IMMEDIATE;")
        conn.execute("ROLLBACK;")
    except sqlite3.OperationalError as exc:
        if "locked" in str(exc).lower() or "busy" in str(exc).lower():
            raise RuntimeError(
                "The invoice database is locked by another program. "
                "Close any other copy or database viewer, then click Restart."
            ) from exc
        raise
    finally:
        conn.close()


def _prepend_unique_dirs(existing: str, candidates: tuple[str, ...]) -> str:
    parts = [p for p in existing.split(":") if p] if existing else []
    to_add = [d for d in candidates if Path(d).is_dir() and d not in parts]
    return ":".join(to_add + parts)


def build_runtime_env(
    base_env: dict[str, str] | None = None,
    *,
    lib_dirs: tuple[str, ...] = ("/opt/homebrew/lib", "/usr/local/lib"),
    bin_dirs: tuple[str, ...] = ("/opt/homebrew/bin", "/usr/local/bin"),
) -> dict[str, str]:
    """Return an environment with Homebrew library and binary paths prepended without duplicates."""
    env = dict(os.environ if base_env is None else base_env)
    dyld = _prepend_unique_dirs(env.get("DYLD_FALLBACK_LIBRARY_PATH", ""), lib_dirs)
    if dyld:
        env["DYLD_FALLBACK_LIBRARY_PATH"] = dyld
    path = _prepend_unique_dirs(env.get("PATH", ""), bin_dirs)
    if path:
        env["PATH"] = path
    return env


def _first_meaningful_line(text: str) -> str:
    for line in text.splitlines():
        stripped = line.strip()
        if not stripped or stripped.startswith("---"):
            continue
        return stripped
    return text.strip()[:120]


def check_python_and_libs(python_exe: str, logger: logging.Logger | None = None) -> None:
    if not Path(python_exe).is_file():
        raise RuntimeError(
            f"Python was not found at {python_exe}. "
            "Check launcher/config.json or click Open logs for details."
        )

    env = build_runtime_env()
    log = logger or logging.getLogger("invoice_launcher")
    log.info(
        "Preflight env: python=%s PATH=%s DYLD_FALLBACK_LIBRARY_PATH=%s",
        python_exe,
        env.get("PATH", ""),
        env.get("DYLD_FALLBACK_LIBRARY_PATH", ""),
    )

    probe = (
        "import importlib, sys\n"
        "missing = []\n"
        "for mod in ('flask', 'flask_login', 'flask_wtf', 'jinja2', 'waitress'):\n"
        "    try:\n"
        "        importlib.import_module(mod)\n"
        "    except ImportError:\n"
        "        missing.append(mod)\n"
        "if missing:\n"
        "    print('MISSING:' + ','.join(missing))\n"
        "    raise SystemExit(2)\n"
        "try:\n"
        "    import tkinter\n"
        "    tk_ok = True\n"
        "except Exception:\n"
        "    tk_ok = False\n"
        "try:\n"
        "    from weasyprint import HTML\n"
        "    HTML(string='<p>ok</p>')\n"
        "    wp_ok = True\n"
        "except ImportError as exc:\n"
        "    print('MISSING:weasyprint')\n"
        "    print(f'PROBE:tkinter={tk_ok} weasyprint=False')\n"
        "    raise SystemExit(2)\n"
        "except Exception as exc:\n"
        "    print(f'PANGO_ERR:{type(exc).__name__}: {exc}')\n"
        "    print(f'PROBE:tkinter={tk_ok} weasyprint=False')\n"
        "    raise SystemExit(3)\n"
        "print(f'PROBE:tkinter={tk_ok} weasyprint={wp_ok}')\n"
    )
    res = subprocess.run([python_exe, "-c", probe], env=env, capture_output=True, text=True, check=False)
    combined = (res.stdout + "\n" + res.stderr).strip()
    log.info("Preflight probe exit=%s output=%s", res.returncode, combined.replace("\n", " | "))

    if res.returncode == 0:
        return

    if "MISSING:" in combined:
        missing_line = [l for l in combined.splitlines() if l.startswith("MISSING:")][0]
        missing_list = missing_line.split("MISSING:", 1)[1].strip()
        raise RuntimeError(
            f"Missing Python package(s): {missing_list}. "
            "Run 'pip install -r requirements.txt' or click Open logs for details."
        )

    if res.returncode == 3 or "PANGO_ERR:" in combined:
        err_lines = [l for l in combined.splitlines() if l.startswith("PANGO_ERR:")]
        detail = err_lines[0].split("PANGO_ERR:", 1)[1].strip() if err_lines else _first_meaningful_line(combined)
        raise RuntimeError(
            f"PDF library could not load ({detail}). "
            "Run 'brew install weasyprint' in Terminal, or click Open logs for details."
        )

    raise RuntimeError(
        f"Startup check failed ({_first_meaningful_line(combined)}). Click Open logs for details."
    )


def spawn_server_process(project_dir: Path, python_exe: str, port: int) -> subprocess.Popen[Any]:
    LOG_DIR.mkdir(parents=True, exist_ok=True)
    env = build_runtime_env()
    env["PORT"] = str(port)
    env["PYTHONUNBUFFERED"] = "1"
    env.pop("FLASK_DEBUG", None)
    with open(SERVER_LOG_FILE, "a", encoding="utf-8") as server_log:
        return subprocess.Popen(
            [python_exe, "-u", "app.py"],
            cwd=str(project_dir),
            env=env,
            stdout=server_log,
            stderr=server_log,
            start_new_session=True,
        )


def get_company_name(project_dir: Path) -> str:
    db_path = project_dir / "invoice_state.db"
    if not db_path.is_file():
        return "Invoice Studio"
    try:
        conn = sqlite3.connect(f"file:{db_path}?mode=ro", uri=True, timeout=0.5)
        try:
            row = conn.execute("SELECT legal_name FROM companies ORDER BY id ASC LIMIT 1").fetchone()
            if row and row[0]:
                return str(row[0])
        finally:
            conn.close()
    except sqlite3.Error:
        pass
    return "Invoice Studio"


def get_backup_dir(project_dir: Path) -> Path:
    env_dir = os.getenv("INVOICE_BACKUP_DIR")
    return Path(env_dir) if env_dir else (project_dir / "backups")


def get_last_backup_label(project_dir: Path) -> str:
    backup_dir = get_backup_dir(project_dir)
    if not backup_dir.is_dir():
        return "Last backup: never"

    candidates = sorted(
        (d for d in backup_dir.iterdir() if d.is_dir() and d.name.startswith("backup-")),
        key=lambda d: d.stat().st_mtime,
        reverse=True,
    )
    if not candidates:
        return "Last backup: never"

    latest = candidates[0]
    dt_local: datetime | None = None
    meta_file = latest / "meta.json"
    if meta_file.is_file():
        try:
            meta = json.loads(meta_file.read_text(encoding="utf-8"))
            raw = meta.get("created_at")
            if raw:
                dt_local = datetime.fromisoformat(raw).astimezone()
        except (OSError, ValueError, json.JSONDecodeError):
            dt_local = None
    if dt_local is None:
        dt_local = datetime.fromtimestamp(latest.stat().st_mtime, tz=timezone.utc).astimezone()

    today = datetime.now().date()
    if dt_local.date() == today:
        return f"Last backup: today {dt_local.strftime('%H:%M')}"
    return f"Last backup: {dt_local.strftime('%Y-%m-%d %H:%M')}"


def run_backup_now(project_dir: Path, python_exe: str) -> tuple[bool, str]:
    script = (
        "from config import DATABASE_PATH, BACKUP_DIR, PDF_STORAGE_DIR, BACKUP_RETENTION_COUNT\n"
        "from core.backup import create_backup\n"
        "m = create_backup(DATABASE_PATH, BACKUP_DIR, pdf_dir=PDF_STORAGE_DIR, "
        "reason='manual', keep=BACKUP_RETENTION_COUNT)\n"
        "print(m['name'])\n"
    )
    res = subprocess.run(
        [python_exe, "-c", script],
        cwd=str(project_dir),
        capture_output=True,
        text=True,
        check=False,
    )
    if res.returncode == 0:
        return True, (res.stdout or "").strip()
    return False, (res.stderr or res.stdout or "Backup failed").strip()


class AppletController:
    """Non-GUI state machine and process manager for the Invoice Studio applet."""

    def __init__(
        self,
        config_path: Path,
        *,
        logger: logging.Logger | None = None,
        on_state_change: Callable[[str, str], None] | None = None,
        is_responding_fn: Callable[[int], bool] = is_invoice_studio_responding,
        is_port_open_fn: Callable[[str, int], bool] = is_port_open,
        preflight_fn: Callable[[Path, str], None] | None = None,
        spawn_fn: Callable[[Path, str, int], Any] = spawn_server_process,
        startup_timeout: float = 90.0,
        poll_interval: float = 0.5,
    ) -> None:
        self.config_path = config_path
        self.logger = logger or setup_logging()
        self.on_state_change = on_state_change
        self._is_responding = is_responding_fn
        self._is_port_open = is_port_open_fn
        self._preflight = preflight_fn
        self._spawn = spawn_fn
        self.startup_timeout = startup_timeout
        self.poll_interval = poll_interval

        self.state: str = STATE_STOPPED
        self.error_message: str = ""
        self.proc: Any | None = None
        self.external_server: bool = False
        self.auto_restarted_once: bool = False
        self.project_dir: Path | None = None
        self.python_exe: str = sys.executable
        self.port: int = 5001

    def _set_state(self, state: str, message: str = "") -> str:
        self.state = state
        self.error_message = message
        if self.on_state_change is not None:
            self.on_state_change(state, message)
        return state

    def _load_and_validate_config(self) -> tuple[Path, str, int]:
        cfg = load_config(self.config_path)
        project_dir = Path(cfg["project_dir"]).resolve()
        python_exe = str(cfg.get("python_executable") or sys.executable)
        port = int(cfg.get("port") or 5001)
        if not project_dir.is_dir() or not (project_dir / "app.py").is_file():
            raise RuntimeError(
                f"Invoice Studio folder was moved or cannot be found at {project_dir}. "
                "Update launcher/config.json with the new location."
            )
        self.project_dir = project_dir
        self.python_exe = python_exe
        self.port = port
        return project_dir, python_exe, port

    def detect_initial_state(self) -> str:
        try:
            _, _, port = self._load_and_validate_config()
        except Exception as exc:
            self.logger.error("Configuration error: %s", exc)
            return self._set_state(STATE_PROBLEM, str(exc))

        if self._is_responding(port):
            self.external_server = True
            self.proc = None
            self.logger.info("Detected already-running Invoice Studio on 127.0.0.1:%s", port)
            return self._set_state(STATE_RUNNING)

        if self._is_port_open("127.0.0.1", port):
            msg = (
                f"Port {port} is already being used by another program. "
                "Close that program and click Restart."
            )
            self.logger.warning(msg)
            return self._set_state(STATE_PROBLEM, msg)

        return self._set_state(STATE_STOPPED)

    def _default_preflight(self, project_dir: Path, python_exe: str) -> None:
        check_db_not_locked(project_dir / "invoice_state.db")
        check_python_and_libs(python_exe, logger=self.logger)

    def start_server(self, *, is_auto_restart: bool = False) -> bool:
        if self.state == STATE_RUNNING and not is_auto_restart:
            return True
        if not is_auto_restart:
            self.auto_restarted_once = False

        self._set_state(STATE_STARTING, "")
        try:
            project_dir, python_exe, port = self._load_and_validate_config()

            if self._is_responding(port):
                self.external_server = True
                self.proc = None
                self._set_state(STATE_RUNNING)
                return True

            if self._is_port_open("127.0.0.1", port):
                raise RuntimeError(
                    f"Port {port} is already being used by another program. "
                    "Close that program and click Restart."
                )

            if self._preflight is not None:
                self._preflight(project_dir, python_exe)
            else:
                self._default_preflight(project_dir, python_exe)

            self.logger.info("Starting server from %s on port %s", project_dir, port)
            self.proc = self._spawn(project_dir, python_exe, port)
            self.external_server = False

            deadline = time.monotonic() + self.startup_timeout
            while time.monotonic() < deadline:
                if self._is_responding(port):
                    self.logger.info("Server ready on 127.0.0.1:%s", port)
                    self._set_state(STATE_RUNNING)
                    return True
                if self.proc.poll() is not None:
                    raise RuntimeError(
                        "Invoice Studio stopped unexpectedly while starting. "
                        "Click Restart to try again, or Open logs for details."
                    )
                time.sleep(self.poll_interval)

            self.stop_server()
            raise RuntimeError(
                "Invoice Studio took too long to start. Click Restart or Open logs for details."
            )
        except Exception as exc:
            self.logger.error("Start failed: %s", exc)
            self.proc = None
            self._set_state(STATE_PROBLEM, str(exc))
            return False

    def poll_health(self) -> str:
        """Check server health (~2s interval); handles clean quit and single auto-restart on crash."""
        if self.state != STATE_RUNNING:
            return self.state

        if self.external_server:
            if self._is_responding(self.port):
                return self.state
            self.external_server = False
            self.logger.info("External server stopped.")
            return self._set_state(STATE_STOPPED)

        if self.proc is None:
            return self._set_state(STATE_STOPPED)

        rc = self.proc.poll()
        if rc is None:
            return self.state

        self.proc = None
        if rc == 0:
            self.logger.info("Server exited cleanly (code 0).")
            return self._set_state(STATE_STOPPED)

        self.logger.warning("Server exited unexpectedly with code %s.", rc)
        if not self.auto_restarted_once:
            self.auto_restarted_once = True
            self.logger.info("Auto-restarting server once...")
            self.start_server(is_auto_restart=True)
            return self.state

        return self._set_state(
            STATE_PROBLEM,
            "Invoice Studio stopped unexpectedly. Click Restart to try again, or Open logs for details.",
        )

    def stop_server(self) -> None:
        """Stop the owned server process cleanly so no orphan remains."""
        proc = self.proc
        self.proc = None
        self.external_server = False

        if proc is not None and proc.poll() is None:
            self.logger.info("Stopping server (SIGTERM)...")
            try:
                proc.terminate()
                proc.wait(timeout=8.0)
            except subprocess.TimeoutExpired:
                self.logger.warning("Server did not exit in 8s; forcing kill.")
                proc.kill()
                try:
                    proc.wait(timeout=2.0)
                except subprocess.TimeoutExpired:
                    pass
            except OSError:
                pass

        self._set_state(STATE_STOPPED)
