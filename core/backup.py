"""SQLite online backup, integrity verification, pruning, restore, and CSV export."""

from __future__ import annotations

import csv
import io
import json
import shutil
import sqlite3
from datetime import datetime, timezone
from decimal import Decimal
from pathlib import Path
from typing import Any


BACKUP_PREFIX = "backup-"


def _paise_to_rupees_str(paise: int | None) -> str:
    value = Decimal(int(paise or 0)) / Decimal("100")
    return f"{value:.2f}"


def check_sqlite_integrity(db_path: str | Path) -> tuple[bool, str]:
    """Run SQLite PRAGMA integrity_check on a database file."""
    path = Path(db_path)
    if not path.is_file():
        return False, "Database file does not exist."
    conn = sqlite3.connect(str(path), timeout=10.0)
    try:
        rows = conn.execute("PRAGMA integrity_check;").fetchall()
        messages = [str(r[0]) for r in rows]
        if messages == ["ok"]:
            return True, "ok"
        return False, "; ".join(messages) or "Unknown integrity error"
    except sqlite3.Error as exc:
        return False, str(exc)
    finally:
        conn.close()


def _dir_size_bytes(path: Path) -> int:
    total = 0
    for item in path.rglob("*"):
        if item.is_file():
            total += item.stat().st_size
    return total


def format_size(num_bytes: int) -> str:
    """Format byte count into a human-readable string."""
    size = float(num_bytes)
    for unit in ("B", "KB", "MB", "GB"):
        if size < 1024 or unit == "GB":
            return f"{size:.1f} {unit}" if unit != "B" else f"{int(size)} B"
        size /= 1024
    return f"{num_bytes} B"


def _unique_backup_folder(backup_root: Path, stamp: str, reason: str) -> Path:
    safe_reason = "".join(ch for ch in reason if ch.isalnum() or ch in ("-", "_")) or "manual"
    base_name = f"{BACKUP_PREFIX}{stamp}-{safe_reason}"
    candidate = backup_root / base_name
    counter = 1
    while candidate.exists():
        candidate = backup_root / f"{base_name}-{counter}"
        counter += 1
    return candidate


def create_backup(
    db_path: str | Path,
    backup_dir: str | Path,
    *,
    pdf_dir: str | Path | None = None,
    reason: str = "manual",
    keep: int = 30,
) -> dict[str, Any]:
    """Create an online SQLite backup + PDFs snapshot, verify integrity, and prune old backups."""
    src_path = Path(db_path)
    if not src_path.is_file():
        raise FileNotFoundError(f"Database not found: {src_path}")

    backup_root = Path(backup_dir)
    backup_root.mkdir(parents=True, exist_ok=True)

    now = datetime.now(timezone.utc)
    stamp = now.strftime("%Y%m%d-%H%M%S")
    target_dir = _unique_backup_folder(backup_root, stamp, reason)
    target_dir.mkdir(parents=True, exist_ok=False)
    dest_db = target_dir / "invoice_state.db"

    try:
        src_conn = sqlite3.connect(str(src_path), timeout=30.0)
        dest_conn = sqlite3.connect(str(dest_db), timeout=30.0)
        try:
            src_conn.backup(dest_conn)
        finally:
            dest_conn.close()
            src_conn.close()

        ok, msg = check_sqlite_integrity(dest_db)
        if not ok:
            raise RuntimeError(f"Backup integrity check failed: {msg}")

        pdf_count = 0
        if pdf_dir is not None:
            pdf_source = Path(pdf_dir)
            if pdf_source.is_dir():
                dest_pdfs = target_dir / "pdfs"
                shutil.copytree(pdf_source, dest_pdfs, dirs_exist_ok=True)
                pdf_count = sum(1 for p in dest_pdfs.rglob("*") if p.is_file())

        size_bytes = _dir_size_bytes(target_dir)
        meta = {
            "name": target_dir.name,
            "created_at": now.isoformat(timespec="seconds"),
            "reason": reason,
            "db_size_bytes": dest_db.stat().st_size,
            "size_bytes": size_bytes,
            "pdf_count": pdf_count,
            "integrity_ok": True,
        }
        (target_dir / "meta.json").write_text(json.dumps(meta, indent=2), encoding="utf-8")
    except Exception:
        shutil.rmtree(target_dir, ignore_errors=True)
        raise

    prune_backups(backup_root, keep=keep)
    meta["path"] = str(target_dir)
    meta["size_label"] = format_size(meta["size_bytes"])
    return meta


def run_daily_backup_if_needed(
    db_path: str | Path,
    backup_dir: str | Path,
    *,
    pdf_dir: str | Path | None = None,
    keep: int = 30,
) -> dict[str, Any] | None:
    """Create a 'daily' backup once per UTC day on first launch if none exists for today."""
    if not Path(db_path).is_file():
        return None
    today_prefix = f"{BACKUP_PREFIX}{datetime.now(timezone.utc).strftime('%Y%m%d')}-"
    backup_root = Path(backup_dir)
    if backup_root.is_dir():
        for entry in backup_root.iterdir():
            if entry.is_dir() and entry.name.startswith(today_prefix) and (entry / "invoice_state.db").is_file():
                return None
    return create_backup(db_path, backup_root, pdf_dir=pdf_dir, reason="daily", keep=keep)


def list_backups(backup_dir: str | Path) -> list[dict[str, Any]]:
    """Return available backups sorted newest-first."""
    backup_root = Path(backup_dir)
    if not backup_root.is_dir():
        return []

    items: list[dict[str, Any]] = []
    for entry in backup_root.iterdir():
        if not entry.is_dir() or not entry.name.startswith(BACKUP_PREFIX):
            continue
        db_file = entry / "invoice_state.db"
        if not db_file.is_file():
            continue

        meta_file = entry / "meta.json"
        meta: dict[str, Any] = {}
        if meta_file.is_file():
            try:
                meta = json.loads(meta_file.read_text(encoding="utf-8"))
            except (json.JSONDecodeError, OSError):
                meta = {}

        size_bytes = int(meta.get("size_bytes") or _dir_size_bytes(entry))
        created_at = meta.get("created_at") or datetime.fromtimestamp(
            entry.stat().st_mtime, tz=timezone.utc
        ).isoformat(timespec="seconds")

        items.append(
            {
                "name": entry.name,
                "path": str(entry),
                "created_at": created_at,
                "reason": meta.get("reason", "backup"),
                "size_bytes": size_bytes,
                "size_label": format_size(size_bytes),
                "pdf_count": int(meta.get("pdf_count") or 0),
                "integrity_ok": bool(meta.get("integrity_ok", True)),
            }
        )

    items.sort(key=lambda item: (item["created_at"], item["name"]), reverse=True)
    return items


def prune_backups(backup_dir: str | Path, keep: int = 30) -> list[str]:
    """Keep only the newest `keep` backups and delete older ones."""
    if keep < 0:
        keep = 0
    backups = list_backups(backup_dir)
    to_remove = backups[keep:]
    removed: list[str] = []
    for item in to_remove:
        shutil.rmtree(item["path"], ignore_errors=True)
        removed.append(item["name"])
    return removed


def restore_backup(
    backup_name: str,
    db_path: str | Path,
    backup_dir: str | Path,
    *,
    pdf_dir: str | Path | None = None,
    keep: int = 30,
) -> dict[str, Any]:
    """Verify backup integrity, take a safety backup, and restore DB + PDFs."""
    if not backup_name or "/" in backup_name or "\\" in backup_name or ".." in backup_name:
        raise ValueError("Invalid backup name.")

    backup_root = Path(backup_dir).resolve()
    source_dir = (backup_root / backup_name).resolve()
    if source_dir.parent != backup_root or not source_dir.is_dir():
        raise FileNotFoundError(f"Backup not found: {backup_name}")

    source_db = source_dir / "invoice_state.db"
    ok, msg = check_sqlite_integrity(source_db)
    if not ok:
        raise ValueError(f"Selected backup failed integrity check: {msg}")

    live_db = Path(db_path)
    safety_meta: dict[str, Any] | None = None
    if live_db.is_file():
        safety_meta = create_backup(
            live_db,
            backup_root,
            pdf_dir=pdf_dir,
            reason="pre-restore",
            keep=max(keep, 1),
        )

    src_conn = sqlite3.connect(str(source_db), timeout=30.0)
    dst_conn = sqlite3.connect(str(live_db), timeout=30.0)
    try:
        src_conn.backup(dst_conn)
    finally:
        dst_conn.close()
        src_conn.close()

    live_ok, live_msg = check_sqlite_integrity(live_db)
    if not live_ok:
        raise RuntimeError(f"Restored database failed integrity check: {live_msg}")

    if pdf_dir is not None:
        backup_pdfs = source_dir / "pdfs"
        if backup_pdfs.is_dir():
            target_pdfs = Path(pdf_dir)
            target_pdfs.mkdir(parents=True, exist_ok=True)
            shutil.copytree(backup_pdfs, target_pdfs, dirs_exist_ok=True)

    return {
        "restored": backup_name,
        "safety_backup": safety_meta["name"] if safety_meta else None,
    }


def export_company_invoices_csv(connection: sqlite3.Connection, company_id: int) -> str:
    """Export all invoices for a single company as UTF-8 CSV (Excel-friendly BOM)."""
    rows = connection.execute(
        """
        SELECT invoice_no, invoice_date, customer_name, buyer_snapshot,
               taxable_total_paise, cgst_total_paise, sgst_total_paise,
               igst_total_paise, grand_total_paise, doc_status
        FROM invoices
        WHERE company_id = ?
        ORDER BY invoice_date DESC, id DESC
        """,
        (int(company_id),),
    ).fetchall()

    output = io.StringIO()
    output.write("\ufeff")
    writer = csv.writer(output)
    writer.writerow(
        [
            "Invoice No",
            "Date",
            "Buyer",
            "GSTIN",
            "Taxable Value",
            "CGST",
            "SGST",
            "IGST",
            "Total",
            "Status",
        ]
    )

    for row in rows:
        buyer_name = row["customer_name"] or ""
        buyer_gstin = ""
        snapshot_raw = row["buyer_snapshot"]
        if snapshot_raw:
            try:
                buyer = json.loads(snapshot_raw)
                buyer_name = buyer.get("name") or buyer_name
                buyer_gstin = buyer.get("gstin") or ""
            except (json.JSONDecodeError, TypeError):
                pass

        writer.writerow(
            [
                row["invoice_no"] or "",
                row["invoice_date"] or "",
                buyer_name,
                buyer_gstin,
                _paise_to_rupees_str(row["taxable_total_paise"]),
                _paise_to_rupees_str(row["cgst_total_paise"]),
                _paise_to_rupees_str(row["sgst_total_paise"]),
                _paise_to_rupees_str(row["igst_total_paise"]),
                _paise_to_rupees_str(row["grand_total_paise"]),
                row["doc_status"] or "",
            ]
        )

    return output.getvalue()
