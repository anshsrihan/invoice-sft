"""Backup, restore, and CSV export blueprint (owner-only)."""

from __future__ import annotations

import re
from typing import Any

from flask import (
    Response,
    abort,
    current_app,
    redirect,
    render_template,
    request,
    session,
    url_for,
)
from flask_login import current_user, login_required

from config import BACKUP_DIR, BACKUP_RETENTION_COUNT, PDF_STORAGE_DIR
from core.backup import (
    create_backup,
    export_company_invoices_csv,
    list_backups,
    restore_backup,
)
from core.security import active_company_for_user, get_user_workspace, record_audit_log
from db.connection import db_session, get_connection

from flask import Blueprint


backup_bp = Blueprint("backup", __name__, url_prefix="/backups")


def _require_owner(conn: Any) -> dict[str, Any]:
    workspace = get_user_workspace(conn, current_user.user_id)
    if not workspace or workspace.get("role") != "owner":
        abort(403)
    return workspace


def _backup_settings() -> tuple[str, str, str, int]:
    db_path = current_app.config["DATABASE_PATH"]
    backup_dir = current_app.config.get("BACKUP_DIR", BACKUP_DIR)
    pdf_dir = current_app.config.get("PDF_STORAGE_DIR", PDF_STORAGE_DIR)
    keep = int(current_app.config.get("BACKUP_RETENTION_COUNT", BACKUP_RETENTION_COUNT))
    return db_path, backup_dir, pdf_dir, keep


@backup_bp.get("/")
@login_required
def index():
    db_path, backup_dir, _, keep = _backup_settings()
    conn = get_connection(db_path)
    try:
        _require_owner(conn)
        active = active_company_for_user(conn, current_user.user_id, session)
    finally:
        conn.close()

    backups = list_backups(backup_dir)
    return render_template(
        "backup/index.html",
        backups=backups,
        backup_dir=str(backup_dir),
        keep_count=keep,
        active_company=active,
        created=request.args.get("created"),
        restored=request.args.get("restored"),
        safety=request.args.get("safety"),
        error=request.args.get("error"),
    )


@backup_bp.post("/create")
@login_required
def create_now():
    db_path, backup_dir, pdf_dir, keep = _backup_settings()
    conn = get_connection(db_path)
    try:
        workspace = _require_owner(conn)
    finally:
        conn.close()

    try:
        meta = create_backup(db_path, backup_dir, pdf_dir=pdf_dir, reason="manual", keep=keep)
    except Exception as exc:
        return redirect(url_for("backup.index", error=str(exc)))

    with db_session(db_path, immediate=True) as tx:
        record_audit_log(
            tx,
            workspace_id=int(workspace["id"]),
            company_id=None,
            user_id=current_user.user_id,
            action="backup_created",
            entity="backup",
            entity_id=meta["name"],
            details={"reason": "manual", "size_bytes": meta["size_bytes"]},
        )

    return redirect(url_for("backup.index", created=meta["name"]))


@backup_bp.post("/<backup_name>/restore")
@login_required
def restore(backup_name: str):
    db_path, backup_dir, pdf_dir, keep = _backup_settings()
    conn = get_connection(db_path)
    try:
        workspace = _require_owner(conn)
    finally:
        conn.close()

    try:
        result = restore_backup(backup_name, db_path, backup_dir, pdf_dir=pdf_dir, keep=keep)
    except Exception as exc:
        return redirect(url_for("backup.index", error=str(exc)))

    with db_session(db_path, immediate=True) as tx:
        record_audit_log(
            tx,
            workspace_id=int(workspace["id"]),
            company_id=None,
            user_id=current_user.user_id,
            action="backup_restored",
            entity="backup",
            entity_id=backup_name,
            details={"safety_backup": result.get("safety_backup")},
        )

    restart_cb = current_app.config.get("RESTART_CALLBACK")
    if callable(restart_cb):
        restart_cb()

    return redirect(
        url_for(
            "backup.index",
            restored=result["restored"],
            safety=result.get("safety_backup") or "",
        )
    )


@backup_bp.get("/export-csv")
@login_required
def export_csv():
    db_path, _, _, _ = _backup_settings()
    conn = get_connection(db_path)
    try:
        _require_owner(conn)
        company = active_company_for_user(conn, current_user.user_id, session)
        if not company:
            abort(400, description="No active company selected.")
        csv_text = export_company_invoices_csv(conn, int(company["id"]))
    finally:
        conn.close()

    slug = re.sub(r"[^A-Za-z0-9_-]+", "-", company["legal_name"]).strip("-") or "company"
    filename = f"{slug}-invoices.csv"
    return Response(
        csv_text,
        mimetype="text/csv; charset=utf-8",
        headers={"Content-Disposition": f'attachment; filename="{filename}"'},
    )
