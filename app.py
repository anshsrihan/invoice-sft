"""Local Flask entry point for the multi-business GST invoice platform."""

from __future__ import annotations

import atexit
import os
import signal
import sys
import threading
import time
from datetime import timedelta
from typing import Any

from flask import Flask, Response, render_template, request, session
from flask_login import LoginManager, current_user
from flask_wtf.csrf import CSRFProtect

from blueprints.auth import auth_bp
from blueprints.backup import backup_bp
from blueprints.companies import companies_bp
from blueprints.invoices import invoices_bp
from config import (
    ALLOW_REGISTRATION,
    BACKUP_DIR,
    BACKUP_RETENTION_COUNT,
    DATABASE_PATH,
    IDLE_TIMEOUT_SECONDS,
    PDF_STORAGE_DIR,
    REMEMBER_COOKIE_DAYS,
    SECRET_KEY,
    SESSION_COOKIE_SECURE,
    get_or_create_secret_key,
)
from core.backup import create_backup, run_daily_backup_if_needed
from core.security import active_company_for_user, get_user_workspace, list_user_companies, load_user_by_id
from db.connection import get_connection
from db.migrations import apply_migrations


csrf = CSRFProtect()
login_manager = LoginManager()
login_manager.login_view = "auth.login"
login_manager.session_protection = "basic"


def create_app(test_config: dict[str, Any] | None = None) -> Flask:
    app = Flask(__name__)
    debug_env = os.getenv("FLASK_DEBUG", "").strip().lower() in {"1", "true", "yes"}
    resolved_secret = SECRET_KEY
    if not resolved_secret and not (test_config and "SECRET_KEY" in test_config):
        resolved_secret = get_or_create_secret_key()

    app.config.from_mapping(
        DATABASE_PATH=DATABASE_PATH,
        SECRET_KEY=resolved_secret,
        ALLOW_REGISTRATION=ALLOW_REGISTRATION,
        BACKUP_DIR=BACKUP_DIR,
        BACKUP_RETENTION_COUNT=BACKUP_RETENTION_COUNT,
        PDF_STORAGE_DIR=PDF_STORAGE_DIR,
        SESSION_COOKIE_HTTPONLY=True,
        SESSION_COOKIE_SAMESITE="Lax",
        SESSION_COOKIE_SECURE=SESSION_COOKIE_SECURE,
        REMEMBER_COOKIE_DURATION=timedelta(days=REMEMBER_COOKIE_DAYS),
        REMEMBER_COOKIE_HTTPONLY=True,
        REMEMBER_COOKIE_SAMESITE="Lax",
        REMEMBER_COOKIE_SECURE=SESSION_COOKIE_SECURE,
        WTF_CSRF_ENABLED=True,
    )
    if test_config:
        app.config.update(test_config)

    is_debug = bool(app.debug or app.config.get("DEBUG") or debug_env)
    if not app.config.get("SECRET_KEY"):
        if is_debug:
            app.config["SECRET_KEY"] = "dev-debug-only-secret-key"
        else:
            raise RuntimeError(
                "SECRET_KEY is not configured. Set INVOICE_SECRET_KEY or FLASK_SECRET_KEY before running."
            )

    apply_migrations(app.config["DATABASE_PATH"])

    csrf.init_app(app)
    login_manager.init_app(app)

    @login_manager.user_loader
    def load_user(user_id: str):
        conn = get_connection(app.config["DATABASE_PATH"])
        try:
            return load_user_by_id(conn, user_id)
        finally:
            conn.close()

    @app.context_processor
    def inject_company_context():
        if not current_user.is_authenticated:
            return {"active_company": None, "user_companies": [], "is_owner": False}
        conn = get_connection(app.config["DATABASE_PATH"])
        try:
            companies = list_user_companies(conn, current_user.user_id)
            active = active_company_for_user(conn, current_user.user_id, session)
            ws = get_user_workspace(conn, current_user.user_id)
            return {
                "active_company": active,
                "user_companies": companies,
                "is_owner": bool(ws and ws.get("role") == "owner"),
            }
        finally:
            conn.close()

    app.register_blueprint(auth_bp)
    app.register_blueprint(backup_bp)
    app.register_blueprint(companies_bp)
    app.register_blueprint(invoices_bp)

    @app.get("/_heartbeat")
    def heartbeat():
        return Response(status=204)

    @app.post("/system/quit")
    def system_quit():
        shutdown_cb = app.config.get("SHUTDOWN_CALLBACK")
        if callable(shutdown_cb):
            shutdown_cb()
        return render_template("system_stopped.html")

    return app


def _run_production_server(port: int) -> None:
    from waitress import create_server

    app = create_app({"DEBUG": False})
    db_path = app.config["DATABASE_PATH"]
    backup_dir = app.config["BACKUP_DIR"]
    pdf_dir = app.config["PDF_STORAGE_DIR"]
    keep = int(app.config["BACKUP_RETENTION_COUNT"])

    def _run_daily_backup_async() -> None:
        try:
            run_daily_backup_if_needed(db_path, backup_dir, pdf_dir=pdf_dir, keep=keep)
        except Exception as exc:
            print(f"Daily backup warning: {exc}", file=sys.stderr)

    threading.Thread(target=_run_daily_backup_async, daemon=True).start()

    last_activity = [time.monotonic()]
    quit_backup_done = threading.Event()

    @app.before_request
    def _track_activity():
        if request.path != "/_health":
            last_activity[0] = time.monotonic()

    def _backup_on_quit() -> None:
        if quit_backup_done.is_set():
            return
        quit_backup_done.set()
        try:
            if os.path.isfile(db_path):
                create_backup(db_path, backup_dir, pdf_dir=pdf_dir, reason="quit", keep=keep)
        except Exception as exc:
            print(f"Quit backup warning: {exc}", file=sys.stderr)

    atexit.register(_backup_on_quit)

    server = create_server(app, host="127.0.0.1", port=port)

    def _shutdown_now() -> None:
        def _worker() -> None:
            time.sleep(0.4)
            _backup_on_quit()
            try:
                server.close()
            except Exception:
                pass
            os._exit(0)

        threading.Thread(target=_worker, daemon=True).start()

    def _restart_now() -> None:
        def _worker() -> None:
            time.sleep(0.5)
            try:
                server.close()
            except Exception:
                pass
            os.execv(sys.executable, [sys.executable, *sys.argv])

        threading.Thread(target=_worker, daemon=True).start()

    app.config["SHUTDOWN_CALLBACK"] = _shutdown_now
    app.config["RESTART_CALLBACK"] = _restart_now

    def _handle_signal(_signum, _frame):
        _backup_on_quit()
        os._exit(0)

    signal.signal(signal.SIGTERM, _handle_signal)
    signal.signal(signal.SIGINT, _handle_signal)

    if IDLE_TIMEOUT_SECONDS > 0:
        def _idle_watchdog() -> None:
            while True:
                time.sleep(15)
                if time.monotonic() - last_activity[0] >= IDLE_TIMEOUT_SECONDS:
                    _backup_on_quit()
                    try:
                        server.close()
                    except Exception:
                        pass
                    os._exit(0)

        threading.Thread(target=_idle_watchdog, daemon=True).start()

    server.run()


if __name__ == "__main__":
    port = int(os.environ.get("PORT", 5001))
    debug_mode = os.environ.get("FLASK_DEBUG", "0").strip().lower() in {"1", "true", "yes"}
    if debug_mode:
        app = create_app({"DEBUG": True})
        app.run(host="127.0.0.1", port=port, debug=True)
    else:
        _run_production_server(port)
