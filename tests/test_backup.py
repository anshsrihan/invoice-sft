import json
import sqlite3
import time

import pytest

from app import create_app
from config import get_or_create_secret_key
from core.backup import (
    check_sqlite_integrity,
    create_backup,
    export_company_invoices_csv,
    list_backups,
    prune_backups,
    restore_backup,
    run_daily_backup_if_needed,
)
from db.connection import db_session, get_connection
from db.migrations import apply_migrations


def _setup_sample_db(db_path):
    apply_migrations(db_path)
    with db_session(db_path, immediate=True) as tx:
        tx.execute(
            "INSERT INTO users(email, password_hash, created_at) VALUES (?, ?, ?)",
            ("owner@example.com", "hash", "2026-01-01T00:00:00Z"),
        )
        user_id = tx.execute("SELECT last_insert_rowid()").fetchone()[0]
        tx.execute(
            "INSERT INTO workspaces(name, created_at) VALUES (?, ?)",
            ("Main Workspace", "2026-01-01T00:00:00Z"),
        )
        ws_id = tx.execute("SELECT last_insert_rowid()").fetchone()[0]
        tx.execute(
            "INSERT INTO memberships(user_id, workspace_id, role) VALUES (?, ?, 'owner')",
            (user_id, ws_id),
        )
        tx.execute(
            """
            INSERT INTO companies(workspace_id, legal_name, invoice_prefix, address, state, state_code, gstin, created_at)
            VALUES (?, 'Alpha Co', 'ALP', '123 Road', 'Maharashtra', '27', '27ABCDE1234F1Z5', '2026-01-01T00:00:00Z')
            """,
            (ws_id,),
        )
        c1_id = tx.execute("SELECT last_insert_rowid()").fetchone()[0]
        tx.execute(
            """
            INSERT INTO companies(workspace_id, legal_name, invoice_prefix, address, state, state_code, gstin, created_at)
            VALUES (?, 'Beta Co', 'BET', '456 Road', 'Karnataka', '29', '29ABCDE1234F1Z5', '2026-01-01T00:00:00Z')
            """,
            (ws_id,),
        )
        c2_id = tx.execute("SELECT last_insert_rowid()").fetchone()[0]

        buyer1 = json.dumps({"name": "Buyer One", "gstin": "27AAAAA0000A1Z5"})
        buyer2 = json.dumps({"name": "Buyer Two", "gstin": "29BBBBB0000B1Z5"})
        tx.execute(
            """
            INSERT INTO invoices(
                company_id, invoice_no, financial_year, invoice_date, doc_status,
                seller_snapshot, buyer_snapshot, customer_name,
                taxable_total_paise, cgst_total_paise, sgst_total_paise, igst_total_paise,
                grand_total_paise, created_at, updated_at
            ) VALUES (?, 'INV-001', '2025-26', '2026-01-10', 'issued', '{}', ?, 'Buyer One',
                      100000, 9000, 9000, 0, 118000, '2026-01-10T10:00:00Z', '2026-01-10T10:00:00Z')
            """,
            (c1_id, buyer1),
        )
        tx.execute(
            """
            INSERT INTO invoices(
                company_id, invoice_no, financial_year, invoice_date, doc_status,
                seller_snapshot, buyer_snapshot, customer_name,
                taxable_total_paise, cgst_total_paise, sgst_total_paise, igst_total_paise,
                grand_total_paise, created_at, updated_at
            ) VALUES (?, 'BETA-001', '2025-26', '2026-01-11', 'issued', '{}', ?, 'Buyer Two',
                      200000, 0, 0, 36000, 236000, '2026-01-11T10:00:00Z', '2026-01-11T10:00:00Z')
            """,
            (c2_id, buyer2),
        )
    return c1_id, c2_id


def test_backup_integrity_and_pdfs(tmp_path):
    db_path = tmp_path / "invoice_state.db"
    pdf_dir = tmp_path / "stored_pdfs"
    pdf_dir.mkdir()
    (pdf_dir / "INV-001.pdf").write_bytes(b"%PDF-1.4 test")
    backup_dir = tmp_path / "backups"

    _setup_sample_db(db_path)

    meta = create_backup(db_path, backup_dir, pdf_dir=pdf_dir, reason="manual", keep=30)
    assert meta["integrity_ok"] is True
    assert meta["pdf_count"] == 1

    ok, msg = check_sqlite_integrity(tmp_path / "backups" / meta["name"] / "invoice_state.db")
    assert ok is True
    assert msg == "ok"


def test_daily_backup_runs_once_per_day(tmp_path):
    db_path = tmp_path / "invoice_state.db"
    backup_dir = tmp_path / "backups"
    _setup_sample_db(db_path)

    first = run_daily_backup_if_needed(db_path, backup_dir)
    second = run_daily_backup_if_needed(db_path, backup_dir)
    assert first is not None
    assert second is None
    assert len(list_backups(backup_dir)) == 1


def test_pruning_keeps_newest_n(tmp_path):
    db_path = tmp_path / "invoice_state.db"
    backup_dir = tmp_path / "backups"
    _setup_sample_db(db_path)

    created = []
    for idx in range(5):
        meta = create_backup(db_path, backup_dir, reason=f"m{idx}", keep=10)
        created.append(meta["name"])
        time.sleep(0.02)

    removed = prune_backups(backup_dir, keep=2)
    assert len(removed) == 3
    remaining = [b["name"] for b in list_backups(backup_dir)]
    assert len(remaining) == 2
    assert set(remaining) == {created[-1], created[-2]}


def test_restore_takes_safety_backup_and_preserves_triggers(tmp_path):
    db_path = tmp_path / "invoice_state.db"
    pdf_dir = tmp_path / "stored_pdfs"
    pdf_dir.mkdir()
    (pdf_dir / "INV-001.pdf").write_bytes(b"%PDF-1.4 v1")
    backup_dir = tmp_path / "backups"

    c1_id, _ = _setup_sample_db(db_path)
    snap = create_backup(db_path, backup_dir, pdf_dir=pdf_dir, reason="snap", keep=30)

    # Mutate live DB after backup (add a second invoice) and PDF
    with db_session(db_path, immediate=True) as tx:
        tx.execute(
            """
            INSERT INTO invoices(
                company_id, invoice_no, financial_year, invoice_date, doc_status,
                seller_snapshot, buyer_snapshot, customer_name,
                taxable_total_paise, cgst_total_paise, sgst_total_paise, igst_total_paise,
                grand_total_paise, created_at, updated_at
            ) VALUES (?, 'INV-002', '2025-26', '2026-01-12', 'issued', '{}', '{}', 'Later Buyer',
                      50000, 4500, 4500, 0, 59000, '2026-01-12T10:00:00Z', '2026-01-12T10:00:00Z')
            """,
            (c1_id,),
        )
    (pdf_dir / "INV-001.pdf").write_bytes(b"%PDF-1.4 modified")

    res = restore_backup(snap["name"], db_path, backup_dir, pdf_dir=pdf_dir, keep=30)
    assert res["restored"] == snap["name"]
    assert res["safety_backup"] is not None

    # Live DB should be back to 1 invoice for c1_id
    conn = get_connection(db_path)
    try:
        rows = conn.execute("SELECT invoice_no FROM invoices WHERE company_id = ?", (c1_id,)).fetchall()
        assert [r["invoice_no"] for r in rows] == ["INV-001"]

        # Immutability trigger must still block DELETE on issued invoice
        with pytest.raises(sqlite3.DatabaseError):
            conn.execute("DELETE FROM invoices WHERE invoice_no = 'INV-001'")
    finally:
        conn.close()

    assert (pdf_dir / "INV-001.pdf").read_bytes() == b"%PDF-1.4 v1"


def test_corrupt_backup_rejected_on_restore(tmp_path):
    db_path = tmp_path / "invoice_state.db"
    backup_dir = tmp_path / "backups"
    _setup_sample_db(db_path)

    bad_dir = backup_dir / "backup-20260101-000000-corrupt"
    bad_dir.mkdir(parents=True)
    (bad_dir / "invoice_state.db").write_bytes(b"not a sqlite database")

    with pytest.raises(ValueError, match="integrity check"):
        restore_backup(bad_dir.name, db_path, backup_dir)


def test_csv_export_is_tenant_isolated(tmp_path):
    db_path = tmp_path / "invoice_state.db"
    c1_id, _ = _setup_sample_db(db_path)

    conn = get_connection(db_path)
    try:
        csv_text = export_company_invoices_csv(conn, c1_id)
    finally:
        conn.close()

    assert "INV-001" in csv_text
    assert "27AAAAA0000A1Z5" in csv_text
    assert "1000.00" in csv_text
    assert "1180.00" in csv_text
    assert "BETA-001" not in csv_text


def test_secret_key_persists_once(tmp_path, monkeypatch):
    monkeypatch.delenv("INVOICE_SECRET_KEY", raising=False)
    monkeypatch.delenv("FLASK_SECRET_KEY", raising=False)
    key_file = tmp_path / ".secret_key"

    first = get_or_create_secret_key(key_file)
    second = get_or_create_secret_key(key_file)
    assert first == second
    assert len(first) == 64


def test_backup_page_owner_only(tmp_path):
    db_path = tmp_path / "invoice_state.db"
    c1_id, _ = _setup_sample_db(db_path)
    with db_session(db_path, immediate=True) as tx:
        tx.execute(
            "INSERT INTO users(email, password_hash, created_at) VALUES (?, ?, ?)",
            ("staff@example.com", "hash", "2026-01-01T00:00:00Z"),
        )
        staff_id = tx.execute("SELECT last_insert_rowid()").fetchone()[0]
        ws_id = tx.execute("SELECT id FROM workspaces LIMIT 1").fetchone()[0]
        tx.execute(
            "INSERT INTO memberships(user_id, workspace_id, role) VALUES (?, ?, 'member')",
            (staff_id, ws_id),
        )

    app = create_app(
        {
            "DATABASE_PATH": str(db_path),
            "BACKUP_DIR": str(tmp_path / "backups"),
            "SECRET_KEY": "test-secret",
            "TESTING": True,
        }
    )
    client = app.test_client()

    # Log in as non-owner member -> 403
    with client.session_transaction() as sess:
        sess["_user_id"] = str(staff_id)
    assert client.get("/backups/").status_code == 403
    assert client.get("/backups/export-csv").status_code == 403

    # Log in as owner -> 200
    with client.session_transaction() as sess:
        sess["_user_id"] = "1"
        sess["active_company_id"] = c1_id
    assert client.get("/backups/").status_code == 200
    csv_resp = client.get("/backups/export-csv")
    assert csv_resp.status_code == 200
    assert b"INV-001" in csv_resp.data
